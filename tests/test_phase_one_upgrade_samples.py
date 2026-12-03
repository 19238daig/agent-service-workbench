"""Four stored, synthetic v1 samples produced by the pre-change release."""
import json
import unittest
from pathlib import Path
from types import SimpleNamespace

from langchain_core.messages import HumanMessage
from sqlalchemy import func, select
from test_action_plans import NOW
from smart_cs.db.database import Database
from smart_cs.db.models import ActionExecution, Ticket, TicketEvent
from smart_cs.persistence.context import GRAPH_VERSION
from smart_cs.persistence.conversations import ConversationRuntime
from smart_cs.repositories.orders import OrderRepository
from smart_cs.repositories.tickets import PostgresTicketRepository
from smart_cs.schemas.errors import ApplicationError
from smart_cs.schemas.identity import IdentityContext
from smart_cs.schemas.tasks import public_plan
from smart_cs.services.access import principal_context
from smart_cs.services.actions import ActionPlanService
from smart_cs.services.approvals import ApprovalService
from smart_cs.services.execution import ActionExecutionService
from smart_cs.services.orders import OrderService
from smart_cs.services.tasks import TaskOrchestrator
from smart_cs.services.tickets import TicketService


class UpgradeSamples(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.samples = json.loads((Path(__file__).parent / 'fixtures' / 'architecture_phase_one_v1.json').read_text(encoding='utf-8'))
        self.db = Database('sqlite+aiosqlite:///:memory:')
        self.addAsyncCleanup(self.db.close)
        await self.db.initialize(create_schema=True)
        async with self.db.engine.begin() as conn:
            await conn.exec_driver_sql('PRAGMA defer_foreign_keys=ON')
            for table, rows in self.samples['tables'].items():
                for row in rows:
                    columns = ','.join(row)
                    params = ','.join('?' for _ in row)
                    await conn.exec_driver_sql(f'INSERT INTO {table} ({columns}) VALUES ({params})', tuple(row.values()))
        self.owner = IdentityContext(subject_id=self.samples['owner'], mode='authenticated_session', authenticated=True)
        self.other = self.owner.model_copy(update={'subject_id': self.samples['other_owner']})
        self.tools = ActionPlanService(OrderService(OrderRepository(self.db), clock=lambda: NOW),
                                      TicketService(PostgresTicketRepository(self.db)), clock=lambda: NOW)
        self.approvals = ApprovalService(self.db, self.tools, clock=lambda: NOW)
        self.executor = ActionExecutionService(self.db, clock=lambda: NOW)

    async def effects(self):
        async with self.db.sessions() as session:
            return [await session.scalar(select(func.count()).select_from(table)) for table in (Ticket, TicketEvent, ActionExecution)]

    async def test_completed_history_can_reopen_under_its_original_owner(self):
        workflow = SimpleNamespace(config={'metadata': {'graph_version': GRAPH_VERSION, 'task_protocols': ['finite-tasks-v1', 'finite-tasks-v2']}})
        runtime = ConversationRuntime(self.db, SimpleNamespace(backend='sqlite'), workflow, None)
        history = await runtime.history(self.samples['completed_session'], self.owner)
        self.assertTrue(history['can_continue'])
        self.assertEqual(history['turn_status'], 'completed')
        self.assertEqual([m['content'] for m in history['messages']], ['我的工单有几张？', '已完成历史查询。'])
        with self.assertRaises(ApplicationError):
            await runtime.history(self.samples['completed_session'], self.other)

    async def test_pending_plan_continues_under_v1_and_performs_the_requested_read(self):
        plan = self.samples['pending_plan']
        self.assertEqual(public_plan(plan)['missing_fields'], ['order_id'])
        order = self.samples['order']
        state = {'session_id': plan['session_id'], 'task_plan': plan,
                 'messages': [HumanMessage(content=plan['goal']), HumanMessage(content='订单号：' + order)],
                 'task_proposal': {'tasks': [], 'slots': {'order_id': order}}, 'turn_id': 'sample-continuation'}
        scheduler = TaskOrchestrator(self.tools, None)
        token = principal_context.set(self.owner)
        self.addCleanup(principal_context.reset, token)
        before = await self.effects()
        for node in (scheduler.initialize, scheduler.dispatch, scheduler.business, scheduler.collect, scheduler.dispatch):
            state.update(await node(state))
        view = public_plan(state['task_plan'])
        self.assertEqual((view['protocol'], view['plan_id'], view['status']), ('finite-tasks-v1', plan['id'], 'completed'))
        self.assertIn(order, state['sub_results'][plan['tasks'][0]['id']])
        self.assertEqual(await self.effects(), before)

    async def test_confirmed_draft_retains_approval_hash_without_executing(self):
        approved = self.samples['approved']
        before = await self.effects()
        draft = await self.approvals.resume_check(self.owner, approved['action_id'])
        self.assertEqual(draft['parameter_hash'], approved['parameter_hash'])
        self.assertEqual(draft['approvals'][0]['decision'], 'approve')
        self.assertFalse(draft['executed'])
        self.assertEqual(await self.effects(), before)

    async def test_committed_receipt_replays_without_duplicating_a_business_effect(self):
        receipt = self.samples['receipt']
        before = await self.effects()
        self.assertEqual(before[-1], 1)
        self.assertEqual(await self.executor.get(self.owner, receipt['action_id']), receipt)
        actual = await self.executor.execute(self.owner, receipt['action_id'], receipt['parameter_hash'])
        self.assertEqual(actual, receipt)
        self.assertEqual(await self.effects(), before)
