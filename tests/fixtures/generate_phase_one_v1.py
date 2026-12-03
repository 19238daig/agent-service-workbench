"""Replay the five baseline probes and capture synthetic v1 upgrade samples.

Run with the source checkout identified in the phase-one acceptance report.
The only database contacted by this script is its new temporary SQLite file.
"""
import argparse
import asyncio
import json
import sqlite3
import subprocess
import sys
from contextlib import closing
from pathlib import Path
from tempfile import NamedTemporaryFile
from unittest.mock import AsyncMock

BASELINE_REVISION = '3b191c58a1d882727505c0a1997276b5b59510c6'


async def generate(path):
    from langchain_core.messages import AIMessage, HumanMessage
    from sqlalchemy import update
    from smart_cs.agents.context import latest_user_turn
    from smart_cs.db.database import Database
    from smart_cs.db.models import ChatMessage, ChatSession, ChatTurn, ExecutionRun, KnowledgeDocument
    from smart_cs.memory.agent import AgenticMemory
    from smart_cs.memory.lexical_knowledge import LexicalKnowledgeMemory
    from smart_cs.persistence.context import GRAPH_VERSION
    from smart_cs.services.access import principal_context
    from smart_cs.services.execution import ActionExecutionService
    from smart_cs.services.tasks import TaskOrchestrator, policy_query
    from test_approvals import ApprovalFixture

    url = 'sqlite+aiosqlite:///' + path.as_posix()
    db = Database(url)
    await db.initialize(create_schema=True)
    fixture = ApprovalFixture()
    fixture.url, fixture.schema = url, None
    await fixture.asyncSetUp()
    try:
        async with db.sessions.begin() as session:
            session.add(KnowledgeDocument(id='expired', title='运送规则', source='synthetic-policy.md',
                version='1', domain='service', content='manual shipping', content_hash='a'*64,
                effective_from='2000-01-01', effective_until='2001-01-01'))
        snapshot = LexicalKnowledgeMemory(await db.knowledge())
        expired = len(snapshot.search('shipping'))
        async with db.sessions.begin() as session:
            await session.execute(update(KnowledgeDocument).values(status='withdrawn'))
        goal = '退款什么时候到账？同时查询我的订单 ORDER-A-001'
        policy = policy_query(goal)
        orch = TaskOrchestrator(None, None)
        identity = principal_context.set(fixture.a)
        try:
            state = {'task_proposal': {'tasks': ['policy_lookup', 'order_query'], 'slots': {'order_id': 'ORDER-A-001'}},
                     'session_id': 'baseline-query', 'messages': [HumanMessage(content=goal)], 'intent_details': {'confidence': 1}}
            state.update(await orch.initialize(state))
            state.update(await orch.dispatch(state))
            state['knowledge_evidence'] = {'status': 'clarify', 'citations': []}
            state.update(await orch.collect(state))
            pending = {'task_proposal': {'tasks': ['order_query']}, 'session_id': 'baseline-pending',
                       'messages': [HumanMessage(content='请查询我的订单')], 'intent_details': {'confidence': 1}}
            pending.update(await orch.initialize(pending))
            pending.update(await orch.dispatch(pending))
        finally:
            principal_context.reset(identity)
        _, history = latest_user_turn([HumanMessage(content='ORDER-A-001'), AIMessage(content='政'*1500),
                                       HumanMessage(content='这笔订单状态如何？')])
        tools = AsyncMock()
        tickets = [{'status': 'closed'}] * 10 + [{'status': 'processing'}]
        async def read(_owner, _name, args):
            return {'tickets': tickets[:args['limit']], 'total': len(tickets)}
        tools.call_read.side_effect = read
        memory = await AgenticMemory(None, tools).follow_up(fixture.a, {}, [])
        probes = {'expired_hits': expired, 'withdrawn_snapshot_hits': len(snapshot.search('shipping')),
                  'fresh_document_count': len(await db.knowledge()), 'rewritten_policy': policy,
                  'task_statuses': [task['status'] for task in state['task_plan']['tasks']],
                  'prior_messages_retained': len(history), 'followup': memory['memory_trace']['stop_reason'],
                  'followup_tools': memory['memory_trace']['operations']}
        assert (expired, probes['withdrawn_snapshot_hits'], probes['fresh_document_count']) == (1, 1, 0)
        assert '七日' in policy and '到账' not in policy
        assert probes['task_statuses'] == ['blocked', 'blocked'] and not history
        assert probes['followup'] == 'no_pending_ticket' and tools.call_read.await_count == 1
        assert pending['task_plan']['status'] == 'needs_information'
        async with db.sessions.begin() as session:
            run_id = '1' * 32
            session.add(ChatSession(id='baseline-completed', user_id=fixture.a.subject_id, thread_id='baseline-thread',
                                    next_sequence=3, graph_version=GRAPH_VERSION))
            await session.flush()
            session.add(ExecutionRun(id=run_id, request_id='2'*32, trace_id='3'*32, session_id='baseline-completed',
                        subject_id=fixture.a.subject_id, status='succeeded', snapshot={}, finished_at=fixture.now))
            await session.flush()
            session.add_all([
                ChatMessage(id='baseline-user-question', session_id='baseline-completed', user_id=fixture.a.subject_id,
                            sequence=1, role='user', content='我的工单有几张？', run_id=run_id),
                ChatMessage(id='baseline-published-reply', session_id='baseline-completed', user_id=fixture.a.subject_id,
                            sequence=2, role='assistant', content='已完成历史查询。', run_id=run_id, metadata_json={'compliance_passed': True}),
            ])
            await session.flush()
            session.add(ChatTurn(id='4'*32, session_id='baseline-completed', user_id=fixture.a.subject_id,
                current_run_id=run_id, graph_version=GRAPH_VERSION, authorization_role='customer', status='completed',
                context_fingerprint='a'*64, model_fingerprint='b'*64, user_message_id='baseline-user-question',
                assistant_message_id='baseline-published-reply'))
        executor = ActionExecutionService(db, clock=lambda: fixture.now)
        async def confirmed():
            draft = await fixture.draft(body=fixture.plan(type='general', order_id=None, requested_amount=None))
            view = await fixture.approvals.create(fixture.a, draft)
            return await fixture.approvals.decide(fixture.a, view['action_id'], fixture.decision(view))
        approved = await confirmed()
        other = await confirmed()
        receipt = await executor.execute(fixture.a, other['action_id'], other['parameter_hash'])
        with closing(sqlite3.connect(path)) as connection:
            connection.row_factory = sqlite3.Row
            tables = {name: [dict(row) for row in connection.execute(f'SELECT * FROM {name}')]
                      for name in ('users', 'orders', 'chat_sessions', 'execution_runs', 'chat_messages',
                                   'chat_turns', 'action_requests', 'approvals', 'tickets', 'ticket_events', 'action_executions')}
        return {'source_commit': BASELINE_REVISION, 'baseline': probes,
                'owner': fixture.a.subject_id, 'other_owner': fixture.b.subject_id, 'order': fixture.order,
                'completed_session': 'baseline-completed', 'pending_plan': pending['task_plan'],
                'approved': {key: approved[key] for key in ('action_id', 'parameter_hash', 'status')},
                'receipt': receipt, 'tables': tables}
    finally:
        await fixture.asyncTearDown()
        await db.close()


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('old_checkout', type=Path)
    parser.add_argument('--save-new-sample', type=Path, help='Optional new output file; existing samples are never replaced.')
    args = parser.parse_args()
    git = ['git', '-C', str(args.old_checkout)]
    if subprocess.check_output([*git, 'rev-parse', 'HEAD'], text=True).strip() != BASELINE_REVISION:
        parser.error(f'Expected the baseline checkout at {BASELINE_REVISION}.')
    subprocess.run([*git, 'diff', '--quiet', 'HEAD', '--', 'src', 'tests'], check=True)
    sys.path[:0] = [str((args.old_checkout / p).resolve(strict=True)) for p in ('src', 'tests')]
    with NamedTemporaryFile(dir=Path.cwd(), prefix='phase-one-fixture-', suffix='.db', delete_on_close=False) as temp:
        temp.close()
        sample = asyncio.run(generate(Path(temp.name)))
    print(json.dumps(sample['baseline'], ensure_ascii=False, indent=2))
    if args.save_new_sample:
        with args.save_new_sample.open('x', encoding='utf-8') as output:
            json.dump(sample, output, ensure_ascii=False, indent=2)
            output.write('\n')
