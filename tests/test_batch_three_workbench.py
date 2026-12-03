"""Authenticated customer turns through the same run and history routes as the workbench."""
import json
import os
import unittest
from datetime import timedelta
from uuid import uuid4

from langchain_core.language_models.fake_chat_models import FakeListChatModel
from sqlalchemy import func, select, update

from smart_cs.agents.references import bind_reference, prepare_references, scoped_references
from smart_cs.db.models import ActionRequest, AuthCredential, ChatMessage, ChatSession, Order, Ticket, TicketEvent, ToolCallRecord, utcnow
from smart_cs.schemas.actions import contract_fingerprint
from smart_cs.services.access import principal_context
from smart_cs.services.auth import hash_password
from test_compliance_reviews import ALLOW_CONTENT
from test_phase_one_workbench import WorkbenchFixture


def route(kind, **slots):
    return {'primary_intent': 'transaction', 'suggested_agent': 'ticket_handler', 'confidence': .99,
            'secondary_intent': kind, 'tasks': [kind], 'slots': slots}


def models(routes, actions):
    def model(values):
        return FakeListChatModel(responses=[json.dumps(x, ensure_ascii=False) for x in values])
    return {'intent_router': model(routes), 'ticket_handler': model(actions), 'knowledge_rag': model(['unused']),
            'compliance_checker': model([ALLOW_CONTENT])}


class BatchThreeWorkbenchTests(WorkbenchFixture, unittest.IsolatedAsyncioTestCase):
    async def test_long_reply_order_reference_and_cross_session_followup(self):
        order = 'ORDER-A-500'
        closed = 'TK-20261201-AC0001'
        active = 'TK-20261201-AC0011'
        password = uuid4().hex
        now = utcnow()
        async with self.db.sessions.begin() as session:
            source = await session.get(Order, self.order)
            session.add(Order(id=order, user_id=self.a.subject_id, product_name='合成商品', paid_amount=source.paid_amount,
                              status='pending_shipment', paid_at=source.paid_at))
            for actor in (self.a, self.b):
                session.add(AuthCredential(user_id=actor.subject_id, login_name=actor.subject_id,
                                           password_hash=hash_password(password)))
            original = await session.get(Ticket, self.ticket)
            original.status = 'closed'
            for index in range(1, 12):
                identifier = f'TK-20261201-AC{index:04d}'
                session.add(Ticket(id=identifier, user_id=self.a.subject_id, status='processing' if identifier == active else 'closed',
                                   type='general', priority='medium', summary='合成工单', updated_at=now-timedelta(days=index)))
            await session.flush()
            for index in range(4):
                session.add(TicketEvent(id=uuid4().hex, ticket_id=closed, actor_id=self.a.subject_id, event_type='note',
                                        to_status='closed', note='合成售后处理记录。' * 47, ticket_version=index+1))

        first = {'action': {'name': 'order_query', 'arguments': {'order_id': order}}}
        dereference = {'action': {'name': 'order_query', 'arguments': {}}}
        scripted = models([route('order_query', order_id=order), route('ticket_events', ticket_id=closed),
                           route('order_query')], [first, dereference])
        async with self.workbench(scripted, password) as (client, turn, factory):
            session_id, reply = await turn(f'只查询订单 {order} 的状态')
            self.assertIn(order, reply['response'])
            self.assertIn('待发货', reply['response'])
            _, timeline = await turn(f'查看工单 {closed} 的事件记录', session_id)
            self.assertGreater(len(timeline['response'].encode()), 4096)
            # A warehouse update between turns must be visible to a fresh read.
            async with self.db.sessions.begin() as session:
                await session.execute(update(Order).where(Order.id == order).values(status='shipped', shipped_at=now, fact_version=2))
            before = await self.facts()
            _, current = await turn('这笔订单现在是什么状态？', session_id)
            self.assertIn(order, current['response'])
            self.assertIn('运输中', current['response'])
            self.assertNotIn(self.order, current['response'])
            history = (await client.get('/api/history/' + session_id)).json()['messages']
            self.assertEqual(history[-1]['content'], current['response'])

            _, previous = await turn('我上次那张工单怎么样了？')
            self.assertIn(closed, previous['response'])
            self.assertIn('已关闭', previous['response'])
            self.assertNotIn(active, previous['response'])
            _, pending = await turn('我还有哪些工单没处理完？')
            self.assertIn(active, pending['response'])
            self.assertNotIn(closed, pending['response'])
            self.assertEqual(pending['memory_trace']['skill']['version'], '2')
            async with self.db.sessions() as session:
                tool_call = (await session.scalars(select(ToolCallRecord).where(
                    ToolCallRecord.run_id == pending['run_id'], ToolCallRecord.operation == 'ticket_list'))).one()
            self.assertEqual((tool_call.request_id, tool_call.phase, tool_call.outcome), (pending['request_id'], 'read', 'hit'))
            listed = await client.get('/api/tickets', params={'status_group': 'active', 'limit': 1})
            self.assertEqual(listed.status_code, 200)
            page = listed.json()
            self.assertEqual([row['ticket_id'] for row in page['tickets']], [active])
            self.assertEqual((page['total'], page['limit'], page['offset'], page['has_more']), (1, 1, 0, False))
            conflict = await client.get('/api/tickets', params={'status_group': 'active', 'status': 'closed'})
            self.assertEqual(conflict.status_code, 422)
            if os.getenv('BATCH_THREE_LIVE_BROWSER') == '1':
                await self.check_live_browser(factory, password, {'ticket': active, 'closed': closed},
                                              script='batch_three_browser.mjs')
            other = await client.post('/api/auth/login', json={'login_name': self.b.subject_id, 'password': password})
            client.headers['Authorization'] = 'Bearer ' + other.json()['access_token']
            denied = await client.get('/api/history/' + session_id)
            self.assertEqual(denied.status_code, 404)
            _, private = await turn('我上次那张工单怎么样了？')
            self.assertNotIn(closed, private['response'])
            self.assertNotIn(active, private['response'])
            self.assertNotIn(order, private['response'])
            self.assertEqual(before, await self.facts())
        async with self.db.sessions() as session:
            drafts = await session.scalar(select(func.count()).select_from(ActionRequest)
                                          .where(ActionRequest.user_id.in_([self.a.subject_id, self.b.subject_id])))
            self.assertEqual(drafts, 0)

    def test_old_draft_recovery_contract_survives_additive_list_filter(self):
        # Recorded from the approved batch 2 code before extending ticket_list.
        self.assertEqual(contract_fingerprint(), '050d5046c711c57d66e4d0f9e9b8990f9376c4561a31c366d306c1c08ac923a0')

    async def test_old_checkpoint_reads_only_its_owner_history_and_clarifies_multiple_candidates(self):
        first, second, other_session = (uuid4().hex for _ in range(3))
        async with self.db.sessions.begin() as session:
            for identifier, owner in [(first, self.a), (second, self.a), (other_session, self.b)]:
                session.add(ChatSession(id=identifier, user_id=owner.subject_id, title='隔离会话', source='authenticated_chat'))
            await session.flush()
            for identifier, owner, order_ids in [
                (first, self.a, ['ORDER-A-101']), (second, self.a, ['ORDER-A-201', 'ORDER-A-202']),
                (other_session, self.b, ['ORDER-B-301']),
            ]:
                for i, order_id in enumerate(order_ids, 1):
                    session.add(ChatMessage(id=uuid4().hex, session_id=identifier, user_id=owner.subject_id,
                                            sequence=i, role='user', content=f'查一下订单 {order_id}'))
        question = '这笔订单怎么样了？'
        token = principal_context.set(self.a)
        try:
            unique = await prepare_references({'session_id': first}, self.db, question)
            self.assertEqual(bind_reference(unique, 'order', question), (True, 'ORDER-A-101'))
            ambiguous = await prepare_references({'session_id': second}, self.db, question)
            self.assertEqual(bind_reference(ambiguous, 'order', question, 'ORDER-A-201'), (True, None))
            self.assertEqual(bind_reference(ambiguous, 'order', '查这笔订单 ORDER-A-201'), (True, 'ORDER-A-201'))
            foreign = await prepare_references({'session_id': other_session}, self.db, question)
            self.assertEqual(bind_reference(foreign, 'order', question), (True, None))
            new = scoped_references({'session_id': second, 'resource_references': unique})
            self.assertEqual(bind_reference(new, 'order', question), (True, None))
        finally:
            principal_context.reset(token)
