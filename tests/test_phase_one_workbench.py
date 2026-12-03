"""Customer HTTP flow: real auth, orchestration, retrieval, tools, SSE and history.

Only the remote model outputs are scripted. All documents and accounts are synthetic.
The PostgreSQL verification runner also uses the real checkpoint store.
"""
import json
import os
import asyncio
import socket
import subprocess
import unittest
from contextlib import ExitStack, asynccontextmanager
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

import httpx
from alembic.config import Config
from alembic.migration import MigrationContext
from alembic.operations import Operations
from alembic.script import ScriptDirectory
from langchain_core.language_models.fake_chat_models import FakeListChatModel
from langgraph.checkpoint.memory import InMemorySaver
from sqlalchemy import func, select, update

from test_approvals import ApprovalFixture
from test_compliance_reviews import ALLOW_CONTENT
from smart_cs.agents.supervisor import create_supervisor_graph
from smart_cs.api import main as api
from smart_cs.db.models import ActionRequest, AuthCredential, ChatSession, KnowledgeChunk, KnowledgeDocument, Order
from smart_cs.durable.executor import RunExecutor
from smart_cs.durable.service import RunService
from smart_cs.ingestion.pipeline import IngestionPipeline
from smart_cs.memory.agent import AgenticMemory
from smart_cs.persistence.postgres import MemoryCheckpointLocks, PostgresCheckpointStore, prepare_checkpoint_store
from smart_cs.schemas.ingestion import DocumentSpec
from smart_cs.schemas.tasks import PROTOCOL, PROTOCOL_V2
from smart_cs.services.auth import hash_password
from smart_cs.services.execution import ActionExecutionService


class WorkbenchFixture(ApprovalFixture):
    @asynccontextmanager
    async def workbench(self, models, password):
        from smart_cs.retrieval.database_lexical import DatabaseLexicalMemory

        if self.schema:
            await prepare_checkpoint_store(self.db)
            store = await PostgresCheckpointStore(self.db).open()
        else:
            store = MemoryCheckpointLocks()
            store.saver = InMemorySaver()
        self.addAsyncCleanup(store.close)
        workflow = create_supervisor_graph(agent_llms=models, long_term_memory=DatabaseLexicalMemory(self.db),
            tool_service=self.service, approval_service=self.approvals, execution_service=ActionExecutionService(self.db),
            checkpointer=store.saver, memory_agent=AgenticMemory(self.db, self.service))
        with ExitStack() as stack:
            for name, value in [('database', self.db), ('checkpoint_store', store), ('graph', workflow), ('PROJECT_ROOT', Path(self.temp.name))]:
                stack.enter_context(patch.object(api, name, value))
            stack.enter_context(patch.dict(os.environ, {'APP_MODE': 'local_demo', 'NEW_SESSION_TASK_PROTOCOL': PROTOCOL_V2}))
            factory = lambda: api.chat_service(workflow)
            runs = RunService(self.db, factory())
            executor = RunExecutor(self.db, factory)
            self.addAsyncCleanup(executor.close)
            for name, value in [('database', self.db), ('run_service_factory', lambda: runs),
                                ('run_submission_enabled', True)]:
                stack.enter_context(patch.object(api.app.state, name, value, create=True))
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=api.app), base_url='http://localhost') as client:
                login = await client.post('/api/auth/login', json={'login_name': self.a.subject_id, 'password': password})
                self.assertEqual(login.status_code, 200, login.text)
                client.headers['Authorization'] = 'Bearer ' + login.json()['access_token']
                async def turn(question, session_id=None):
                    payload = {'message': question, 'client_request_id': uuid4().hex}
                    if session_id:
                        payload['session_id'] = session_id
                    posted = await client.post('/api/runs', json=payload)
                    self.assertEqual(posted.status_code, 202, posted.text)
                    job = posted.json()
                    await executor.execute(job['run_id'])
                    stream = await client.get('/api/runs/' + job['run_id'] + '/events')
                    self.assertEqual(stream.status_code, 200)
                    events = [json.loads(line[5:]) for line in stream.text.splitlines() if line.startswith('data:')]
                    self.assertEqual(events[-1]['type'], 'complete', events[-1])
                    return job['session_id'], events[-1]

                yield client, turn, factory


    async def check_live_browser(self, factory, password, scenario, *, script='phase_one_browser.mjs'):
        """Open the built React client on an ephemeral loopback port against this test DB."""
        import uvicorn

        project = Path(__file__).resolve().parents[1]
        with socket.socket() as listener:
            listener.bind(('127.0.0.1', 0))
            origin = f'http://127.0.0.1:{listener.getsockname()[1]}'
            config = uvicorn.Config(api.app, lifespan='off', log_level='warning', access_log=False)
            server = uvicorn.Server(config)
            service = asyncio.create_task(server.serve(sockets=[listener]))
            worker = RunExecutor(self.db, factory)
            try:
                async with asyncio.timeout(10):
                    while not server.started:
                        if service.done():
                            await service
                            self.fail('Local test HTTP server exited before startup')
                        await asyncio.sleep(.05)
                worker.start()
                with patch.dict(os.environ, {'APP_ORIGINS': origin, 'AUTH_COOKIE_SECURE': 'false'}):
                    await asyncio.to_thread(subprocess.run,
                        ['node', str(project / 'tests' / 'fixtures' / script)],
                        input=json.dumps([origin, self.a.subject_id, password, scenario]).encode(),
                        cwd=project / 'frontend', check=True, timeout=150)
            finally:
                await worker.close()
                server.should_exit = True
                await service


class WorkbenchFlowTests(WorkbenchFixture, unittest.IsolatedAsyncioTestCase):
    async def test_protocol_migration_and_downgrade_guard(self):
        """Exercise the production revision against a connection-local pre-upgrade table."""
        config = Config(str(Path(__file__).resolve().parents[1] / 'alembic.ini'))
        revision = ScriptDirectory.from_config(config).get_revision('0018_session_task_protocol').module
        def migrate_and_check(connection):
            connection.exec_driver_sql('CREATE TEMP TABLE chat_sessions (id TEXT PRIMARY KEY)')
            connection.exec_driver_sql("INSERT INTO chat_sessions (id) VALUES ('legacy')")
            with Operations.context(MigrationContext.configure(connection)):
                revision.upgrade()
                self.assertEqual(connection.exec_driver_sql('SELECT * FROM chat_sessions').one(), ('legacy', None))
                revision.downgrade()
                revision.upgrade()
                connection.exec_driver_sql("INSERT INTO chat_sessions VALUES ('new', 'finite-tasks-v2')")
                with self.assertRaisesRegex(RuntimeError, 'dual reader'):
                    revision.downgrade()
                self.assertEqual(connection.exec_driver_sql("SELECT task_protocol FROM chat_sessions WHERE id='new'").scalar_one(), PROTOCOL_V2)
            connection.exec_driver_sql('DROP TABLE chat_sessions')
        async with self.db.engine.begin() as connection:
            await connection.run_sync(migrate_and_check)

    async def test_login_policy_and_order_then_withdraw_and_read_history(self):
        root = Path(self.temp.name)
        order_id = 'ORDER-A-001'
        question = '退款什么时候到账？同时帮我查询订单 ORDER-A-001'
        claim = '本店审核通过后，退款在三个工作日内原路到账。'
        source = root / '时效政策.md'
        source.write_text('# 退款到账时效\n\n' + claim, encoding='utf-8')
        spec = DocumentSpec(source_key='phase-one-timing', title='退款到账时效', version='v1',
                            domain='consumer_reference', source_type='business_document', publisher='本地验收',
                            license='test-only', effective_from='2020-01-01', access_scope='public')
        ingested = await IngestionPipeline(self.db, root=root).ingest(source, spec, publish=True)
        doc_id = ingested['document_id']
        password = uuid4().hex
        async with self.db.sessions.begin() as session:
            base = await session.get(Order, self.order)
            session.add(Order(id=order_id, user_id=self.a.subject_id, product_name='验收耳机',
                              paid_amount=base.paid_amount, status=base.status, paid_at=base.paid_at))
            session.add(AuthCredential(user_id=self.a.subject_id, login_name=self.a.subject_id,
                                       password_hash=hash_password(password)))
            chunk_id = await session.scalar(select(KnowledgeChunk.id).where(
                KnowledgeChunk.document_id == doc_id, KnowledgeChunk.content.contains(claim)))
        self.assertIsNotNone(chunk_id)
        route = {'primary_intent': 'transaction', 'secondary_intent': 'compound', 'confidence': 0.99,
                 'suggested_agent': 'ticket_handler', 'tasks': ['policy_lookup', 'order_query'],
                 'clauses': {'policy_lookup': '退款什么时候到账', 'order_query': '同时帮我查询订单 ORDER-A-001'},
                 'slots': {'order_id': order_id}}
        draft = {'status': 'answered', 'claims': [{'text': claim, 'references': [{'chunk_id': chunk_id, 'quote': claim}]}]}
        support = {'status': 'supported', 'answers_question': True, 'scope_valid': True,
                   'claims': [{'claim': 1, 'supported': True}]}
        models = {role: FakeListChatModel(responses=[json.dumps(v, ensure_ascii=False) for v in replies])
                  for role, replies in {'intent_router': [route], 'ticket_handler': ['unused'],
                                        'knowledge_rag': [draft, support],
                                        'compliance_checker': [ALLOW_CONTENT]}.items()}
        before = await self.facts()
        async with self.workbench(models, password) as (client, turn, factory):
            session_id, first = await turn(question)
            self.assertEqual(first['task_plan']['status'], 'completed', first)
            self.assertEqual(first['task_plan']['protocol'], PROTOCOL_V2)
            self.assertIn(claim, first['response'])
            self.assertIn(order_id, first['response'])
            self.assertEqual(first['citations'][0]['document_id'], doc_id)
            file_url = first['citations'][0]['url']
            self.assertEqual((await client.get(file_url)).status_code, 200)
            async with self.db.sessions.begin() as session:
                await session.execute(update(KnowledgeDocument).where(KnowledgeDocument.id == doc_id).values(status='withdrawn'))
            self.assertEqual((await client.get(file_url)).status_code, 404)
            # Rolling back the rollout setting does not reinterpret an existing conversation.
            with patch.dict(os.environ, {'NEW_SESSION_TASK_PROTOCOL': PROTOCOL}):
                _, second = await turn(question, session_id)
            self.assertEqual(second['task_plan']['protocol'], PROTOCOL_V2)
            self.assertEqual(second['task_plan']['status'], 'partial', second)
            self.assertEqual(second['citations'], [])
            self.assertEqual(second['knowledge_result']['reason_code'], 'no_evidence')
            self.assertEqual(second['task_plan']['tasks'][0]['reason_code'], 'POLICY_EVIDENCE_UNAVAILABLE')
            self.assertNotIn(claim, second['response'])
            self.assertIn(order_id, second['response'])
            history = await client.get('/api/history/' + session_id)
            self.assertEqual(history.status_code, 200)
            messages = history.json()['messages']
            self.assertEqual([m['content'] for m in messages if m['role'] == 'assistant'],
                             [first['response'], second['response']])
            if os.environ.get('PHASE_ONE_LIVE_BROWSER') == '1':
                await self.check_live_browser(factory, password, question)
            from smart_cs.retrieval.database_lexical import DatabaseLexicalMemory
            from smart_cs.schemas.errors import ApplicationError
            for error, reason, notice in (
                (ConnectionError(), 'retrieval_unavailable', '知识检索暂不可用'),
                (ApplicationError('LEXICAL_CAPACITY_EXCEEDED', '测试资料超过上限', 503), 'capacity_exceeded', '检索容量'),
            ):
                with self.subTest(reason=reason), patch.object(DatabaseLexicalMemory, 'search', side_effect=error):
                    _, event = await turn(question)
                    self.assertEqual(event['knowledge_result']['reason_code'], reason)
                    self.assertEqual(event['task_plan']['tasks'][0]['reason_code'], 'POLICY_RETRIEVAL_UNAVAILABLE')
                    self.assertEqual(event['task_plan']['status'], 'partial')
                    self.assertIn(notice, event['response'])
                    self.assertIn(order_id, event['response'])
        async with self.db.sessions() as session:
            self.assertEqual((await session.get(ChatSession, session_id)).task_protocol, PROTOCOL_V2)
            self.assertEqual(await session.scalar(select(func.count()).select_from(ActionRequest)
                .where(ActionRequest.session_id == session_id)), 0)
        self.assertEqual(before, await self.facts())
