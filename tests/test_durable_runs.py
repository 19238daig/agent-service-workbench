"""Commands, checkpoints, public SSE replay and cancellation independent of HTTP."""
import asyncio
import json
import os
from pathlib import Path
import subprocess
import sys
import unittest
from contextlib import suppress
from datetime import timedelta
from types import SimpleNamespace
from uuid import uuid4
from unittest.mock import patch
import httpx
from alembic.config import Config
from alembic.migration import MigrationContext
from alembic.operations import Operations
from alembic.script import ScriptDirectory
from fastapi import FastAPI
from sqlalchemy import inspect,select,func,text,update
from langgraph.graph import StateGraph,END
from langgraph.checkpoint.memory import InMemorySaver
from langchain_core.messages import AIMessage
from test_action_plans import ActionPlanFixture
from smart_cs.agents.supervisor import AgentState
from smart_cs.db.database import Database
from smart_cs.db.models import AuthCredential,Base,RunControl,RunEvent,ChatMessage,ChatSession,ChatTurn,ExecutionRun,ModelCallRecord,ModelBudgetAttempt,ToolCallRecord,User,utcnow
from smart_cs.durable.policy import QueuePolicy
from smart_cs.durable.service import RunService
from smart_cs.durable.executor import RunExecutor
from smart_cs.durable.store import EventStore, public_event
from smart_cs.durable.context import run_attempt
from smart_cs.persistence.conversations import ConversationRuntime
from smart_cs.persistence.postgres import MemoryCheckpointLocks,PostgresCheckpointStore,prepare_checkpoint_store
from smart_cs.persistence.context import GRAPH_VERSION,execution_binding
from smart_cs.services.chat import ChatService
from smart_cs.repositories.runs import DatabaseRunRepository
from smart_cs.schemas.chat import ChatRequest
from smart_cs.schemas.errors import ApplicationError
from smart_cs.observability.models import invoke_model
from smart_cs.observability.context import RunObservation, run_context
from smart_cs.performance.budget import estimate_input
from smart_cs.performance.policy import ServingPolicy
from smart_cs.tracing.otel_config import AgentMetrics
from smart_cs.api.dependencies import current_identity
from smart_cs.api.observability import install_error_handlers
from smart_cs.api.runs import router


@unittest.skipUnless(os.getenv('AUTH_VERIFY_SCHEMA'), 'Requires an isolated PostgreSQL migration schema')
class BatchFiveMigrationTests(unittest.IsolatedAsyncioTestCase):
    async def test_revision_adds_ledgers_to_existing_schema_without_rewriting_history(self):
        database = Database(os.environ['DATABASE_URL'], schema=os.environ['AUTH_VERIFY_SCHEMA'])
        self.addAsyncCleanup(database.close)
        config = Config(str(Path(__file__).resolve().parents[1] / 'alembic.ini'))
        revision = ScriptDirectory.from_config(config).get_revision('0019_usage_and_tool_ledger').module
        audit_tables = {'model_budget_attempts', 'tool_call_records'}
        owner = uuid4().hex
        session_id = uuid4().hex

        def upgrade(connection):
            context = MigrationContext.configure(connection)
            with Operations.context(context):
                revision.upgrade()
            tables = set(inspect(connection).get_table_names(schema=database.schema))
            self.assertTrue(audit_tables <= tables)
            self.assertEqual(revision.down_revision, '0018_session_task_protocol')

        async with database.engine.begin() as connection:
            await connection.run_sync(lambda conn: Base.metadata.create_all(conn, tables=[
                table for table in Base.metadata.sorted_tables if table.name not in audit_tables]))
        async with database.sessions.begin() as session:
            session.add(User(id=owner, display_name='Legacy fixture'))
            await session.flush()
            session.add(ChatSession(id=session_id, user_id=owner, title='Existing conversation'))
        async with database.engine.begin() as connection:
            await connection.run_sync(upgrade)
        async with database.sessions() as session:
            self.assertEqual((await session.get(ChatSession, session_id)).title, 'Existing conversation')
            for table in (ModelBudgetAttempt, ToolCallRecord):
                self.assertEqual(await session.scalar(select(func.count()).select_from(table)), 0)


class DurableRunsTests(ActionPlanFixture,unittest.IsolatedAsyncioTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        if cls.schema:
            async def prepare():
                db=Database(cls.url,schema=cls.schema)
                try:await prepare_checkpoint_store(db)
                finally:await db.close()
            asyncio.run(prepare())
    async def asyncSetUp(self):
        await super().asyncSetUp()
        async with self.db.sessions.begin() as s:
            s.add_all([AuthCredential(user_id=i.subject_id,login_name=i.subject_id,password_hash='fixture-not-a-password',enabled=True) for i in [self.a,self.b,self.admin]])
        if self.schema:self.store=await PostgresCheckpointStore(self.db).open()
        else:self.store=MemoryCheckpointLocks();self.store.saver=InMemorySaver()
        self.calls={};self.hold=None;self.entered=asyncio.Event();self.release=asyncio.Event()
        self.repo=DatabaseRunRepository(self.db)
        graph=StateGraph(AgentState);fixture=self
        class Model:
            def __init__(self,name):self.name=name;self.model_name='fixture-'+name
            async def ainvoke(self,*args):
                fixture.calls[self.name]=fixture.calls.get(self.name,0)+1
                if fixture.hold==self.name:fixture.entered.set();await fixture.release.wait()
                return AIMessage(content='reviewed answer',usage_metadata={'input_tokens':5,'output_tokens':2,'total_tokens':7})
        async def intent(state):
            await invoke_model(Model('intent_router'),'fixture')
            return {**(execution_binding.get() or {}),'intent':'clarification','sub_results':{'draft':'PRIVATE_DRAFT_SENTINEL'}}
        async def compliance(state):
            await invoke_model(Model('compliance_check'),'fixture')
            return {'compliance_passed':True}
        async def synthesize(state):return {'final_response':'reviewed answer','messages':[AIMessage(content='reviewed answer')]}
        for name,node in [('intent_router',intent),('compliance_check',compliance),('synthesize',synthesize)]:graph.add_node(name,node)
        graph.set_entry_point('intent_router');graph.add_edge('intent_router','compliance_check');graph.add_edge('compliance_check','synthesize');graph.add_edge('synthesize',END)
        self.graph=graph.compile(checkpointer=self.store.saver).with_config(metadata={'graph_version':GRAPH_VERSION,'agent_writes_enabled':False,'workflow_models':{'intent_router':'fixture'}})
        self.chat=ChatService(self.graph,None,self.repo,AgentMetrics(),ConversationRuntime(self.db,self.store,self.graph,self.repo))
        self.runs=RunService(self.db,self.chat);self.executor=RunExecutor(self.db,lambda:self.chat)
    async def asyncTearDown(self):
        await self.executor.close();await self.store.close();await super().asyncTearDown()
    async def submit(self,**kwargs):
        request=ChatRequest(message='question',client_request_id=kwargs.pop('key',uuid4().hex),**kwargs)
        return await self.runs.submit(request,self.a)
    async def state(self,identifier):
        async with self.db.sessions() as s:return await s.get(RunControl,identifier)
    async def running(self,job):
        task=asyncio.create_task(self.executor.execute(job['run_id']))
        await asyncio.wait_for(self.entered.wait(),10)
        return task

    async def test_submit_is_durable_and_idempotent_without_model_calls(self):
        key=uuid4().hex;a=await self.submit(key=key);b=await self.submit(key=key)
        self.assertEqual(a['run_id'],b['run_id']);self.assertFalse(self.calls)
        self.assertEqual(a['status'],'queued')
        with self.assertRaisesRegex(ApplicationError,'RUN_IDEMPOTENCY_CONFLICT'):
            await self.runs.submit(ChatRequest(message='changed',client_request_id=key),self.a)
        async with self.db.sessions() as s:self.assertEqual(await s.scalar(select(func.count()).select_from(ChatMessage).where(ChatMessage.session_id==a['session_id'])),1)

    async def test_admission_rejects_without_creating_messages_and_preserves_idempotency(self):
        async with self.db.sessions() as session:
            queued = await session.scalar(select(func.count()).select_from(RunControl).where(RunControl.status == 'queued'))
        self.runs.policy = QueuePolicy(max_active_per_user=1, max_queued=queued + 2)
        key = uuid4().hex
        job = await self.submit(key=key)
        second = await self.runs.submit(ChatRequest(message='another user', client_request_id=uuid4().hex), self.b)
        app = FastAPI()
        install_error_handlers(app)
        app.include_router(router)
        app.state.run_service_factory = lambda: self.runs
        caller = self.a
        app.dependency_overrides[current_identity] = lambda: caller
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://local') as client:
            repeated = await client.post('/api/runs', json={'message': 'question', 'client_request_id': key})
            self.assertEqual(repeated.status_code, 202)
            self.assertEqual(repeated.json()['run_id'], job['run_id'])
            conflict = await client.post('/api/runs', json={'message': 'changed', 'client_request_id': key})
            self.assertEqual(conflict.status_code, 409)
            for caller, code in [(self.a, 'RUN_USER_ACTIVE_LIMIT'), (self.admin, 'RUN_QUEUE_FULL')]:
                rejected_key = uuid4().hex
                rejected = await client.post('/api/runs', json={'message': 'rejected', 'client_request_id': rejected_key})
                self.assertEqual(rejected.status_code, 429)
                self.assertEqual(rejected.json()['error']['code'], code)
                self.assertEqual(rejected.headers['retry-after'], '3')
                self.assertEqual((await client.get('/api/runs/by-request/' + rejected_key)).status_code, 404)
        async with self.db.sessions() as session:
            for model, owner_key in [(ChatSession, ChatSession.user_id), (ChatTurn, ChatTurn.user_id),
                                     (ChatMessage, ChatMessage.user_id), (ExecutionRun, ExecutionRun.subject_id)]:
                count = await session.scalar(select(func.count()).select_from(model).where(
                    owner_key.in_([self.a.subject_id, self.b.subject_id, self.admin.subject_id])))
                self.assertEqual(count, 2, model.__tablename__)
        await self.runs.cancel(job['run_id'], self.a)
        await self.runs.cancel(second['run_id'], self.b)

    async def test_authenticated_compatibility_routes_share_admission(self):
        from smart_cs.api import main as api

        job = await self.submit()
        with patch.dict(os.environ, {'RUN_MAX_ACTIVE_PER_USER': '1'}), \
             patch.object(api, 'database', self.db), patch.object(api, 'require_graph', return_value=self.graph), \
             patch.object(api, 'chat_service', return_value=self.chat), \
             patch.object(api.app.state, 'run_submission_enabled', True, create=True), \
             patch.dict(api.app.dependency_overrides, {current_identity: lambda: self.a}):
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=api.app), base_url='http://local') as client:
                for path in ['/api/chat', '/api/chat/stream', f"/api/sessions/{job['session_id']}/resume"]:
                    body = {'client_request_id': uuid4().hex}
                    if '/chat' in path:
                        body['message'] = 'quota on existing entry point'
                    reply = await client.post(path, json=body)
                    self.assertEqual(reply.status_code, 429, path)
                    self.assertEqual(reply.headers['retry-after'], '3')
                    self.assertEqual(reply.json()['error']['code'], 'RUN_USER_ACTIVE_LIMIT')
        self.assertFalse(self.calls)
        await self.runs.cancel(job['run_id'], self.a)

    @unittest.skipUnless(os.getenv('AUTH_VERIFY_SCHEMA'), 'Requires a restricted PostgreSQL schema')
    async def test_admission_locks_are_per_user_and_preserve_quotas(self):
        worker = Path(__file__).parent / 'fixtures' / 'run_admission_worker.py'

        async def spawn(specs, max_user, max_queue):
            processes = [subprocess.Popen([sys.executable, str(worker), actor_id, str(max_user), str(max_queue), key],
                stdout=subprocess.PIPE, stderr=subprocess.PIPE) for actor_id, key in specs]
            try:
                for process in processes:
                    ready = await asyncio.wait_for(asyncio.to_thread(process.stdout.readline), 25)
                    self.assertEqual(ready.strip(), b'ready')
                results = await asyncio.gather(*(asyncio.to_thread(p.communicate, timeout=25) for p in processes))
                output = []
                for process, (stdout, stderr) in zip(processes, results):
                    self.assertEqual(process.returncode, 0, stderr.decode(errors='replace')[-1500:])
                    output.append(json.loads(stdout))
                return output
            finally:
                for process in processes:
                    if process.poll() is None:
                        process.kill()
                    await asyncio.to_thread(process.wait)
                    process.stdout.close()
                    process.stderr.close()

        async with self.db.sessions() as session:
            baseline = await session.scalar(select(func.count()).select_from(RunControl).where(RunControl.status == 'queued'))
        # Holding one owner's lock must not block another owner's submission.
        other = subprocess.Popen([sys.executable, str(worker), self.b.subject_id, '2', str(baseline + 5), uuid4().hex],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        try:
            async with self.db.sessions.begin() as session:
                await self.runs.lock_user(session, self.a.subject_id)
                ready = await asyncio.wait_for(asyncio.to_thread(other.stdout.readline), 25)
                self.assertEqual(ready.strip(), b'ready')
                line = await asyncio.wait_for(asyncio.to_thread(other.stdout.readline), 25)
                independent = json.loads(line)
                self.assertIn('run_id', independent)
            await self.runs.cancel(independent['run_id'], self.b)
        finally:
            if other.poll() is None:
                other.kill()
            await asyncio.to_thread(other.wait)
            other.stdout.close()
            other.stderr.close()
        # Same-owner duplicate submissions stay idempotent across processes.
        key = uuid4().hex
        first, second = await spawn([(self.a.subject_id, key), (self.a.subject_id, key)], 2, baseline + 5)
        self.assertEqual(first['run_id'], second['run_id'])
        await self.runs.cancel(first['run_id'], self.a)
        # Per-user active quota still holds for concurrent same-owner submissions.
        results = await spawn([(self.a.subject_id, uuid4().hex), (self.a.subject_id, uuid4().hex)], 1, baseline + 5)
        self.assertEqual([row['code'] for row in results if 'code' in row], ['RUN_USER_ACTIVE_LIMIT'])
        winner = next(row for row in results if 'run_id' in row)
        await self.runs.cancel(winner['run_id'], self.a)
        # Global queue capacity is still enforced under the short queue-slot lock.
        results = await spawn([(self.a.subject_id, uuid4().hex), (self.b.subject_id, uuid4().hex)], 2, baseline + 1)
        self.assertEqual([row['code'] for row in results if 'code' in row], ['RUN_QUEUE_FULL'])
        winner = next(row for row in results if 'run_id' in row)
        await self.runs.cancel(winner['run_id'], self.a if winner['owner'] == self.a.subject_id else self.b)

    async def test_full_worker_expires_waiting_run_and_only_explicit_retry_executes_it(self):
        self.executor.concurrency = 1
        self.hold = 'intent_router'
        running = await self.submit()
        expired = await self.submit()
        task = await self.running(running)
        self.executor.tasks[running['run_id']] = task
        try:
            async with self.db.sessions.begin() as session:
                await session.execute(update(RunControl).where(RunControl.run_id.in_([running['run_id'], expired['run_id']]))
                                      .values(created_at=utcnow() - timedelta(minutes=5)))
            await self.executor.scan()
            await self.executor.scan()
            detail, events = await self.runs.page(expired['run_id'], self.a, 0)
            self.assertEqual(detail['status'], 'failed')
            self.assertEqual([row['event'] for row in events], ['queued', 'error'])
            self.assertEqual(events[-1]['data']['code'], 'RUN_QUEUE_EXPIRED')
            self.assertEqual((await self.state(running['run_id'])).status, 'running')
            self.assertEqual(self.calls, {'intent_router': 1})
            history = await self.chat.conversations.history(expired['session_id'], self.a)
            self.assertIsNone(history['active_run_id'])
            self.assertTrue(history['can_resume'])
            self.assertEqual(history['run_error_code'], 'RUN_QUEUE_EXPIRED')
            self.assertEqual(len(history['messages']), 1)
        finally:
            self.release.set()
            await task
        retry = await self.runs.submit(ChatRequest(message='resume', session_id=expired['session_id']), self.a,
                                      resume=True, expected_run_id=expired['run_id'], client_request_id=uuid4().hex)
        self.assertNotEqual(retry['run_id'], expired['run_id'])
        self.assertEqual(retry['turn_id'], expired['turn_id'])
        await self.executor.execute(retry['run_id'])
        history = await self.chat.conversations.history(expired['session_id'], self.a)
        self.assertEqual([m['role'] for m in history['messages']], ['user', 'assistant'])
        self.assertEqual(self.calls, {'intent_router': 2, 'compliance_check': 2})

    async def test_terminal_event_and_reviewed_history_commit_together(self):
        job=await self.submit();await self.executor.execute(job['run_id'])
        detail=await self.runs.detail(job['run_id'],self.a);self.assertEqual(detail['status'],'succeeded',detail)
        state,events=await self.runs.page(job['run_id'],self.a,0)
        self.assertEqual([e['id'] for e in events],list(range(1,len(events)+1)))
        self.assertEqual(events[-1]['data']['response'],'reviewed answer')
        history=await self.chat.conversations.history(job['session_id'],self.a)
        self.assertEqual(len(history['messages']),2);self.assertNotIn('PRIVATE_DRAFT_SENTINEL',json.dumps(events))
        record=await self.repo.get(job['run_id'],self.a.subject_id)
        self.assertEqual(len(record['model_calls']),2);self.assertEqual(record['usage']['observed_started_calls'],2)

    async def start_budget_fixture(self):
        job = await self.submit()
        token = uuid4().hex
        async with self.db.sessions.begin() as session:
            control = await session.get(RunControl, job['run_id'])
            control.status = 'running'
            control.attempt_token = token
            control.lease_until = utcnow() - timedelta(seconds=5)
            run = await session.get(ExecutionRun, control.run_id)
        store = EventStore(self.db)
        observation = RunObservation(run.id, run.request_id, run.trace_id, sink=store.model_call, durable_budget=True)
        return job, observation, {'run_id': job['run_id'], 'token': token}

    async def test_concurrent_model_attempts_share_last_reservation_and_missing_usage_keeps_it(self):
        job, observation, binding = await self.start_budget_fixture()
        entered, release = asyncio.Event(), asyncio.Event()
        calls = 0

        class MissingUsageModel:
            async def ainvoke(self, messages):
                nonlocal calls
                calls += 1
                entered.set()
                await release.wait()
                return AIMessage(content='fixed response')

        model = MissingUsageModel()
        messages = ['fixed prompt']
        estimated, basis = estimate_input(model, messages, {})
        policy = ServingPolicy(max_output_tokens=128, reported_token_budget=estimated + 128)
        scope = run_attempt.set(binding)
        run_scope = run_context.set(observation)
        try:
            with patch('smart_cs.performance.policy.ServingPolicy.deployed', return_value=policy):
                pending = asyncio.create_task(invoke_model(model, messages))
                try:
                    await asyncio.wait_for(entered.wait(), 10)
                    with self.assertRaisesRegex(ApplicationError, 'MODEL_TOKEN_BUDGET_EXCEEDED'):
                        await invoke_model(model, messages)
                finally:
                    release.set()
                    await pending
                with self.assertRaisesRegex(ApplicationError, 'MODEL_TOKEN_BUDGET_EXCEEDED'):
                    await invoke_model(model, messages)
        finally:
            run_context.reset(run_scope)
            run_attempt.reset(scope)
        self.assertEqual(calls, 1)
        async with self.db.sessions() as session:
            row = (await session.scalars(select(ModelBudgetAttempt).where(ModelBudgetAttempt.run_id == job['run_id']))).one()
            self.assertEqual((row.state, row.estimate_basis, row.charged_tokens), ('unverified', basis, policy.reported_token_budget))
            self.assertIsNone(row.reported_total)
        await self.executor.execute(job['run_id'])

    async def test_recovery_refunds_unsent_and_keeps_dispatched_occupancy(self):
        policy = ServingPolicy(max_output_tokens=128, reported_token_budget=336)
        self.enterContext(patch('smart_cs.performance.policy.ServingPolicy.deployed', return_value=policy))
        job, _, binding = await self.start_budget_fixture()
        run_scope = run_attempt.set(binding)
        try:
            store = EventStore(self.db)
            estimate = {'estimated_input': 40, 'output_limit': 128, 'basis': 'utf8_json_envelope',
                        'attempt_limit': 16, 'token_limit': policy.reported_token_budget}
            calls = [dict(id=uuid4().hex, kind='chat', run_id=job['run_id'], budget=estimate,
                          model='fixture', agent_role='fixture', operation='fixture') for _ in range(2)]
            for call in calls:
                await store.model_call('reserve', call)
            await store.model_call('start', calls[1])
        finally:
            run_attempt.reset(run_scope)
        await self.executor.execute(job['run_id'])
        async with self.db.sessions() as session:
            before_send = await session.get(ModelBudgetAttempt, calls[0]['id'])
            after_send = await session.get(ModelBudgetAttempt, calls[1]['id'])
            self.assertEqual((before_send.state, before_send.charged_tokens), ('released', 0))
            self.assertEqual((after_send.state, after_send.charged_tokens, after_send.reported_input), ('unverified', 168, None))
        retry = await self.runs.submit(ChatRequest(message='resume', session_id=job['session_id']), self.a,
                                      resume=True, expected_run_id=job['run_id'], client_request_id=uuid4().hex)
        await self.executor.execute(retry['run_id'])
        detail = await self.runs.detail(retry['run_id'], self.a)
        self.assertEqual(detail['result_event']['code'], 'MODEL_TOKEN_BUDGET_EXCEEDED')
        self.assertFalse(self.calls)

    async def test_reported_overage_blocks_retry_of_the_same_turn(self):
        job, observation, binding = await self.start_budget_fixture()
        model = SimpleNamespace(ainvoke=lambda messages: asyncio.sleep(0, result=AIMessage(content='synthetic',
            usage_metadata={'input_tokens': 400, 'output_tokens': 40, 'total_tokens': 440})))
        scope = run_attempt.set(binding)
        run_scope = run_context.set(observation)
        try:
            with patch('smart_cs.performance.policy.ServingPolicy.deployed', return_value=ServingPolicy(max_output_tokens=128)):
                await invoke_model(model, ['short'])
                with self.assertRaisesRegex(ApplicationError, 'MODEL_TOKEN_BUDGET_EXCEEDED'):
                    await invoke_model(model, ['short'])
        finally:
            run_context.reset(run_scope)
            run_attempt.reset(scope)
        async with self.db.sessions() as session:
            row = (await session.scalars(select(ModelBudgetAttempt).where(ModelBudgetAttempt.run_id == job['run_id']))).one()
            self.assertEqual((row.state, row.reported_input, row.charged_tokens), ('settled', 400, 440))
            self.assertGreater(row.overage_tokens, 0)
        await self.executor.execute(job['run_id'])

    async def test_retry_has_distinct_attempt_and_retains_partial_fields(self):
        job, observation, binding = await self.start_budget_fixture()
        turns = 0

        class RetryModel:
            async def ainvoke(self, messages):
                nonlocal turns
                turns += 1
                if turns == 1:
                    raise ApplicationError('MODEL_UNAVAILABLE', 'fixed provider rejection', 503)
                return SimpleNamespace(response_metadata={'token_usage': {'prompt_tokens': 9}})

        scope = run_attempt.set(binding)
        run_scope = run_context.set(observation)
        try:
            await invoke_model(RetryModel(), ['retry example'])
        finally:
            run_context.reset(run_scope)
            run_attempt.reset(scope)
        async with self.db.sessions() as session:
            attempts = (await session.scalars(select(ModelBudgetAttempt).where(ModelBudgetAttempt.run_id == job['run_id'])
                                              .order_by(ModelBudgetAttempt.created_at))).all()
            calls = (await session.scalars(select(ModelCallRecord).where(ModelCallRecord.run_id == job['run_id'])
                                           .order_by(ModelCallRecord.sequence))).all()
        self.assertEqual([row.id for row in attempts], [row.id for row in calls])
        self.assertEqual([row.payload['attempt'] for row in calls], [1, 2])
        self.assertEqual([row.state for row in attempts], ['unverified', 'unverified'])
        self.assertEqual((attempts[1].reported_input, attempts[1].reported_output, attempts[1].reported_total), (9, None, None))
        self.assertGreater(attempts[1].charged_tokens, 9)
        await self.executor.execute(job['run_id'])

    async def test_disconnect_and_reconnect_do_not_reexecute(self):
        self.hold='compliance_check';job=await self.submit();task=await self.running(job)
        stream=self.runs.subscribe(job['run_id'],self.a,0);frame=await anext(stream)
        self.assertIn('id: 1',frame);await stream.aclose()
        self.assertEqual((await self.state(job['run_id'])).status,'running')
        self.release.set();await task;before=dict(self.calls)
        replay=[f async for f in self.runs.subscribe(job['run_id'],self.a,1)]
        self.assertIn('event: complete',''.join(replay));self.assertEqual(self.calls,before)
        self.assertNotIn('id: 1\n',''.join(replay))

    async def test_subscription_failures_are_categorized_without_leaking_details(self):
        job=await self.submit();await self.executor.execute(job['run_id'])
        foreign=[frame async for frame in self.runs.subscribe(job['run_id'],self.b,0)]
        payload=json.loads(foreign[0].split('data: ',1)[1])
        self.assertEqual((payload['type'],payload['code'],payload['category'],payload['retryable'],payload['stage']),
                         ('subscription_error','RUN_NOT_FOUND','not_found',False,'read'))
        ahead=[frame async for frame in self.runs.subscribe(job['run_id'],self.a,99999)]
        payload=json.loads(ahead[0].split('data: ',1)[1])
        self.assertEqual((payload['code'],payload['category'],payload['retryable']),('RUN_CURSOR_AHEAD','cursor',False))
        with patch.object(self.runs,'page',side_effect=RuntimeError('private storage detail')):
            failed=[frame async for frame in self.runs.subscribe(job['run_id'],self.a,0)]
        payload=json.loads(failed[0].split('data: ',1)[1])
        self.assertEqual((payload['code'],payload['category'],payload['retryable'],payload['stage']),
                         ('SUBSCRIPTION_FAILED','unexpected',True,'read'))
        self.assertNotIn('private storage detail',failed[0])

    async def test_idle_subscription_waits_instead_of_polling_the_database(self):
        job=await self.submit();calls=0
        original=self.runs.page
        async def counted(*args,**kwargs):
            nonlocal calls
            calls+=1
            return await original(*args,**kwargs)
        self.runs.idle_poll_seconds=10.0;self.runs.heartbeat_seconds=300.0
        with patch.object(self.runs,'page',side_effect=counted):
            stream=self.runs.subscribe(job['run_id'],self.a,0);frame=await anext(stream)
            self.assertIn('id: 1',frame)
            await asyncio.sleep(.35)
            self.assertLessEqual(calls,2)
            await stream.aclose()

    async def test_committed_events_wake_subscribers_without_waiting_for_the_poll_interval(self):
        self.hold='compliance_check';job=await self.submit();task=await self.running(job)
        self.runs.idle_poll_seconds=10.0;self.runs.heartbeat_seconds=300.0
        async def collect():
            return [frame async for frame in self.runs.subscribe(job['run_id'],self.a,0)]
        reader=asyncio.create_task(collect())
        await asyncio.sleep(.15)
        self.release.set();await asyncio.wait_for(task,10)
        frames=await asyncio.wait_for(reader,2.5)
        self.assertIn('event: complete',''.join(frames))

    async def test_duplicate_executors_only_one_graph(self):
        self.hold='intent_router';job=await self.submit();task=await self.running(job)
        other=RunExecutor(self.db,lambda:self.chat)
        await other.execute(job['run_id']);self.release.set();await task
        await other.execute(job['run_id']);self.assertEqual(self.calls,{'intent_router':1,'compliance_check':1})

    async def test_cancel_queued_never_invokes_model(self):
        job=await self.submit();result=await self.runs.cancel(job['run_id'],self.a)
        self.assertEqual(result['status'],'cancelled');await self.executor.execute(job['run_id']);self.assertFalse(self.calls)
        detail=await self.runs.detail(job['run_id'],self.a);self.assertEqual(detail['result_event']['code'],'RUN_CANCELLED')

    async def test_explicit_cancel_stops_following_nodes(self):
        self.hold='intent_router';job=await self.submit();task=await self.running(job)
        await self.runs.cancel(job['run_id'],self.a);await asyncio.wait_for(task,10)
        self.assertEqual(self.calls,{'intent_router':1});self.assertEqual((await self.state(job['run_id'])).status,'cancelled')
        history=await self.chat.conversations.history(job['session_id'],self.a);self.assertEqual(len(history['messages']),1)

    async def test_active_run_cannot_be_resumed(self):
        job=await self.submit()
        with self.assertRaisesRegex(ApplicationError,'RUN_STILL_ACTIVE'):
            await self.runs.submit(ChatRequest(message='resume',session_id=job['session_id']),self.a,resume=True,client_request_id=uuid4().hex)

    async def test_abandoned_run_requires_explicit_resume(self):
        job=await self.submit()
        async with self.db.sessions.begin() as s:
            await s.execute(update(RunControl).where(RunControl.run_id==job['run_id']).values(status='running',attempt_token=uuid4().hex,lease_until=utcnow()-timedelta(minutes=1)))
        await self.executor.execute(job['run_id']);self.assertFalse(self.calls)
        self.assertEqual((await self.state(job['run_id'])).status,'interrupted')
        await self.executor.execute(job['run_id']);self.assertFalse(self.calls)
        resumed=await self.runs.submit(ChatRequest(message='resume',session_id=job['session_id']),self.a,resume=True,client_request_id=uuid4().hex)
        await self.executor.execute(resumed['run_id']);self.assertEqual((await self.state(resumed['run_id'])).status,'succeeded')
        self.assertEqual(self.calls,{'intent_router':1,'compliance_check':1})

    async def test_cancellation_and_explicit_resume_use_checkpoint(self):
        self.hold='compliance_check';job=await self.submit();task=await self.running(job)
        await self.runs.cancel(job['run_id'],self.a);await task;self.release.set();self.hold=None
        resumed=await self.runs.submit(ChatRequest(message='resume',session_id=job['session_id']),self.a,resume=True,client_request_id=uuid4().hex)
        await self.executor.execute(resumed['run_id'])
        self.assertEqual((await self.state(resumed['run_id'])).status,'succeeded')
        self.assertEqual(self.calls['intent_router'],1);self.assertEqual(self.calls['compliance_check'],2)

    async def test_revoked_account_is_not_executed(self):
        job=await self.submit()
        async with self.db.sessions.begin() as s:await s.execute(update(AuthCredential).where(AuthCredential.user_id==self.a.subject_id).values(enabled=False))
        await self.executor.execute(job['run_id']);self.assertFalse(self.calls)
        self.assertEqual((await self.state(job['run_id'])).status,'failed')

    async def test_foreign_reader_and_cursor_validation(self):
        job=await self.submit();await self.executor.execute(job['run_id'])
        for call in [self.runs.detail(job['run_id'],self.b),self.runs.page(job['run_id'],self.b,0),self.runs.cancel(job['run_id'],self.b)]:
            with self.assertRaisesRegex(ApplicationError,'RUN_NOT_FOUND'):await call
        with self.assertRaisesRegex(ApplicationError,'RUN_CURSOR_AHEAD'):await self.runs.page(job['run_id'],self.a,99999)

    async def test_atomic_publication_failure_recovers_completed_checkpoint(self):
        job=await self.submit();original=public_event;failed=[False]
        def fail_once(payload):
            if payload['type']=='complete' and not failed[0]:failed[0]=True;raise RuntimeError('transaction failure before publication')
            return original(payload)
        with patch('smart_cs.durable.store.public_event',fail_once):await self.executor.execute(job['run_id'])
        self.assertEqual((await self.state(job['run_id'])).status,'failed')
        async with self.db.sessions() as s:self.assertEqual(await s.scalar(select(func.count()).select_from(ChatMessage).where(ChatMessage.session_id==job['session_id'])),1)
        before=dict(self.calls)
        resumed=await self.runs.submit(ChatRequest(message='resume',session_id=job['session_id']),self.a,resume=True,client_request_id=uuid4().hex)
        await self.executor.execute(resumed['run_id']);self.assertEqual(self.calls,before)
        self.assertEqual((await self.state(resumed['run_id'])).status,'succeeded')

    async def test_http_last_event_id_and_owner_boundary(self):
        job=await self.submit();await self.executor.execute(job['run_id'])
        app=FastAPI();app.include_router(router);install_error_handlers(app);app.state.run_service_factory=lambda:self.runs
        app.dependency_overrides[current_identity]=lambda:self.a
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),base_url='http://test') as client:
            path='/api/runs/'+job['run_id']+'/events'
            response=await client.get(path,headers={'Last-Event-ID':'1'})
            self.assertEqual(response.status_code,200);self.assertIn('event: complete',response.text);self.assertNotIn('id: 1\n',response.text)
            self.assertEqual((await client.get(path,headers={'Last-Event-ID':'-1'})).status_code,400)
            self.assertEqual((await client.get(path+'?after=2',headers={'Last-Event-ID':'1'})).status_code,400)
            lookup=await client.get('/api/runs/by-request/'+(await self.state(job['run_id'])).client_request_id)
            self.assertEqual(lookup.json()['run_id'],job['run_id'])
            app.dependency_overrides[current_identity]=lambda:self.b
            self.assertEqual((await client.get(path)).status_code,404)

    async def test_event_projection_does_not_store_raw_graph_objects(self):
        with self.assertRaises(ValueError):public_event({'type':'on_chat_model_stream','raw':'PRIVATE'})
        value=public_event({'type':'node_start','node':'intent_router','raw':'PRIVATE'})
        self.assertNotIn('raw',value)
        value=public_event({'type':'answer_delta','delta':'已审核片段','raw':'PRIVATE'})
        self.assertEqual(value['delta'],'已审核片段');self.assertNotIn('raw',value)
        with self.assertRaises(ValueError):public_event({'type':'answer_delta','delta':''})

    async def test_runtime_limit_stops_following_nodes(self):
        self.hold='intent_router';self.executor.max_seconds=1
        job=await self.submit();task=await self.running(job)
        await asyncio.wait_for(task,10)
        detail=await self.runs.detail(job['run_id'],self.a)
        self.assertEqual(detail['result_event']['code'],'RUN_TIME_LIMIT');self.assertEqual(self.calls,{'intent_router':1})


from test_approvals import ApprovalFixture

class DurableExecutionTests(ApprovalFixture,unittest.IsolatedAsyncioTestCase):
    async def setup_run(self):
        from smart_cs.db.models import ChatSession
        from smart_cs.observability.context import RequestCorrelation
        from smart_cs.services.chat import PreparedRun
        state=await self.draft();view=await self.approvals.create(self.a,state)
        await self.approvals.decide(self.a,view['action_id'],self.decision(view))
        token=uuid4().hex
        async with self.db.sessions.begin() as s:
            s.add(AuthCredential(user_id=self.a.subject_id,login_name=self.a.subject_id,password_hash='fixture',enabled=True))
            run=await s.get(ExecutionRun,state['run_id']);session=await s.get(ChatSession,state['session_id']);turn=await s.get(ChatTurn,state['turn_id'])
            session.active_run_id=run.id;session.next_sequence=2
            p=PreparedRun(self.a,session.id,RequestCorrelation(run.request_id,run.trace_id,run.id),run.id,persistent=True,
                thread_id=session.thread_id,turn_id=turn.id,user_message_id=turn.user_message_id,durable=True,attempt_token=token)
            self.runtime=ConversationRuntime(self.db,None,None,DatabaseRunRepository(self.db));p.record=self.runtime.record(p);run.snapshot=p.record
            s.add(RunControl(run_id=run.id,user_id=self.a.subject_id,session_id=session.id,turn_id=turn.id,client_request_id=uuid4().hex,
                request_hash='a'*64,kind='new',status='running',attempt_token=token,next_event_sequence=1))
        return p,view
    async def execute(self,view):
        from smart_cs.services.execution import ActionExecutionService
        return await ActionExecutionService(self.db,clock=lambda:self.now).execute(self.a,view['action_id'],view['parameter_hash'])
    async def test_cancelled_run_cannot_commit_approved_action(self):
        from smart_cs.durable.context import run_attempt
        from smart_cs.db.models import ActionExecution
        p,view=await self.setup_run()
        async with self.db.sessions.begin() as s:await s.execute(update(RunControl).where(RunControl.run_id==p.run_id).values(status='cancel_requested'))
        binding=run_attempt.set({'run_id':p.run_id,'token':p.attempt_token})
        try:
            with self.assertRaisesRegex(ApplicationError,'RUN_CANCELLED'):await self.execute(view)
        finally:run_attempt.reset(binding)
        async with self.db.sessions() as s:self.assertIsNone(await s.get(ActionExecution,view['action_id']))
    async def test_stale_executor_token_cannot_commit_action(self):
        from smart_cs.durable.context import run_attempt
        p,view=await self.setup_run();binding=run_attempt.set({'run_id':p.run_id,'token':uuid4().hex})
        try:
            with self.assertRaisesRegex(ApplicationError,'RUN_CANCELLED'):await self.execute(view)
        finally:run_attempt.reset(binding)
    async def test_cancel_after_commit_preserves_receipt(self):
        from smart_cs.durable.context import run_attempt
        p,view=await self.setup_run();binding=run_attempt.set({'run_id':p.run_id,'token':p.attempt_token})
        runs=RunService(self.db,SimpleNamespace(conversations=None))
        try:
            receipt=await self.execute(view)
            await runs.cancel(p.run_id,self.a)
            await self.runtime.finish(p,{**p.record,'status':'cancelled','error_code':'RUN_CANCELLED'},[],None)
            result=await runs.detail(p.run_id,self.a)
            self.assertEqual(result['status'],'cancelled');self.assertEqual(result['result_event']['action_execution'],receipt)
        finally:run_attempt.reset(binding)
    async def test_two_guarded_executors_commit_one_receipt(self):
        if not self.schema:self.skipTest('Requires PostgreSQL transaction row locking')
        from smart_cs.durable.context import run_attempt
        from smart_cs.db.models import ActionExecution
        p,view=await self.setup_run();binding=run_attempt.set({'run_id':p.run_id,'token':p.attempt_token})
        try:a,b=await asyncio.gather(self.execute(view),self.execute(view))
        finally:run_attempt.reset(binding)
        self.assertEqual(a,b)
        async with self.db.sessions() as s:self.assertEqual(await s.scalar(select(func.count()).select_from(ActionExecution).where(ActionExecution.action_id==view['action_id'])),1)
