from datetime import date
import os
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock
from uuid import uuid4

from langchain_core.messages import AIMessage, HumanMessage
from sqlalchemy import select

from smart_cs.agents.context import latest_user_turn
from smart_cs.db.database import Database
from smart_cs.db.models import ChatSession, MemoryEvent, User
from smart_cs.memory.agent import AgenticMemory
from smart_cs.memory.ledger import (
    change_profile, profile_at, profile_command, rebuild_views, record_result, summaries,
)
from smart_cs.schemas.chat import ChatRequest, ChatResponse
from smart_cs.schemas.errors import ApplicationError
from smart_cs.schemas.identity import IdentityContext
from smart_cs.services.access import principal_context
from smart_cs.services.chat import ChatService


class AgentMemoryTests(IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        schema = os.getenv('AUTH_VERIFY_SCHEMA')
        url = os.environ['DATABASE_URL'] if schema else 'sqlite+aiosqlite:///:memory:'
        self.db = Database(url, schema=schema)
        await self.db.initialize(create_schema=True)
        self.owner = 'owner-' + uuid4().hex
        self.other = 'other-' + uuid4().hex
        self.session_id = uuid4().hex
        self.actor = IdentityContext(subject_id=self.owner, authenticated=True, mode='authenticated_session')
        async with self.db.sessions.begin() as session:
            session.add_all([User(id=identifier, display_name='Fixture') for identifier in (self.owner, self.other)])
            await session.flush()
            session.add(ChatSession(id=self.session_id, user_id=self.owner, title='Fixture', source='authenticated_chat'))

    async def asyncTearDown(self):
        await self.db.close()

    async def test_effective_and_recorded_time_correction_and_replay(self):
        async with self.db.sessions.begin() as s:
            original = await change_profile(s, self.owner, 'reply_style', 'concise', date(2026, 11, 1),
                                            'source-one', expected_version=0)
            future = await change_profile(s, self.owner, 'reply_style', 'detailed', date(2026, 12, 1),
                                          'source-two', expected_version=1)
            self.assertEqual((await profile_at(s, self.owner, date(2026, 11, 30)))['reply_style']['value'], 'concise')
            self.assertEqual((await profile_at(s, self.owner, date(2026, 12, 1)))['reply_style']['value'], 'detailed')
            correction = await change_profile(s, self.owner, 'reply_style', 'detailed', date(2026, 12, 2),
                                               'correction', expected_version=2, supersedes_version=2)
            duplicate = await change_profile(s, self.owner, 'reply_style', 'detailed', date(2026, 12, 2),
                                              'correction', expected_version=2, supersedes_version=2)
            self.assertEqual(correction.id, duplicate.id)
            self.assertEqual(correction.supersedes_event_id, future.id)
            with self.assertRaisesRegex(ApplicationError, 'MEMORY_VERSION_CONFLICT'):
                await change_profile(s, self.owner, 'reply_style', 'concise', date(2026, 12, 2),
                                     'stale', expected_version=2)
            day = date(2026, 12, 1)
            latest = await profile_at(s, self.owner, day)
            self.assertEqual(latest['reply_style']['event_id'], original.id)
            self.assertEqual(latest['reply_style']['valid_to'], '2026-12-02')
            old = await profile_at(s, self.owner, day, future.recorded_at)
            self.assertEqual(old['reply_style']['event_id'], future.id)
            self.assertEqual(await profile_at(s, self.other, day), {})
            self.assertEqual(await rebuild_views(s, self.owner), 3)
            self.assertEqual(await profile_at(s, self.owner, day), latest)

    async def test_agent_revalidates_old_ticket_and_proactively_executes_read_skill(self):
        ticket = 'TK-20261201-AB1234'
        old = ChatService(None, None, None, None).prepare(
            ChatRequest(message='fixture', session_id=self.session_id), self.actor)
        reply = ChatResponse(response='旧工单曾经待处理', session_id=self.session_id, intent='ticket_handler',
                             compliance_passed=True, action_plan={'tool': 'ticket_query', 'parameters': {'ticket_id': ticket}})
        async with self.db.sessions.begin() as s:
            await record_result(s, old, 'completed', reply, 'old-message')
            await record_result(s, old, 'completed', reply, 'old-message')
            await change_profile(s, self.owner, 'follow_up', 'suggest', date(2020, 1, 1), 'opt-in')
        tools = AsyncMock()
        tools.call_read.side_effect = [
            {'ticket_id': ticket, 'status': 'closed'},
            {'tickets': [{'ticket_id': 'TK-20261201-CD1234', 'status': 'processing'}], 'total': 11, 'has_more': True},
            ApplicationError('TICKET_NOT_FOUND', 'missing', 404),
        ]
        agent = AgenticMemory(self.db, tools)
        token = principal_context.set(self.actor)
        try:
            result = await agent.process({'session_id': 'new-session', 'messages': [HumanMessage(content='我上次那张工单怎么样了？')]})
            greeted = await agent.process({'session_id': 'new-session', 'messages': [HumanMessage(content='你好')]})
            missing = await agent.process({'session_id': 'new-session', 'messages': [HumanMessage(content='上次那张工单呢？')],
                                           'task_plan': {'status': 'needs_information'}})
            ordinary = await agent.process({'session_id': 'new-session', 'messages': [HumanMessage(content='退货有什么条件？')]})
            continued = await agent.process({'session_id': self.session_id, 'messages': [
                HumanMessage(content='旧问题'), AIMessage(content='长' * 2000), HumanMessage(content='你好'),
            ]})
        finally:
            principal_context.reset(token)
        self.assertEqual([call.args[1:] for call in tools.call_read.await_args_list], [
            ('ticket_query', {'ticket_id': ticket}), ('ticket_list', {'status_group': 'active', 'limit': 10}),
            ('ticket_query', {'ticket_id': ticket}),
        ])
        self.assertTrue(result['memory_handled'])
        self.assertFalse(ordinary['memory_handled'])
        self.assertFalse(continued['memory_handled'])
        self.assertIn('已关闭', result['sub_results']['memory_agent'])
        self.assertIn('11 张在办工单', greeted['sub_results']['memory_agent'])
        self.assertIn('TK-20261201-CD1234', greeted['sub_results']['memory_agent'])
        self.assertNotIn(ticket, missing['sub_results']['memory_agent'])
        self.assertEqual(missing['memory_trace']['stop_reason'], 'previous_ticket_unavailable')
        self.assertNotIn('task_plan', missing)
        self.assertNotIn('旧工单曾经待处理', str(result))
        self.assertEqual(result['memory_trace']['stop_reason'], 'live_ticket_verified')
        async with self.db.sessions() as s:
            own = await summaries(s, self.owner, topic='ticket')
            self.assertEqual(len(own), 1)
            self.assertEqual(own[0]['event_id'], result['memory_trace']['source_event_ids'][0])
            self.assertEqual(await summaries(s, self.other), [])
            event = await s.scalar(select(MemoryEvent).where(MemoryEvent.id == own[0]['event_id']))
            self.assertNotIn('旧工单曾经待处理', str(event.payload))


    async def test_recent_question_history_is_owner_scoped_and_excludes_current_turn(self):
        from smart_cs.db.models import ChatMessage
        async with self.db.sessions.begin() as s:
            s.add(ChatSession(id='other-session', user_id=self.other, title='Other', source='authenticated_chat'))
            await s.flush()
            s.add_all([
                ChatMessage(id='q-old-1', session_id=self.session_id, user_id=self.owner, sequence=1, role='user',
                            content='我之前问过退款政策。'),
                ChatMessage(id='q-old-2', session_id=self.session_id, user_id=self.owner, sequence=2, role='user',
                            content='我的耳机能退款吗？'),
                ChatMessage(id='q-other', session_id='other-session', user_id=self.other, sequence=1, role='user',
                            content='其他用户的隐私问题'),
                ChatMessage(id='q-current', session_id=self.session_id, user_id=self.owner, sequence=3, role='user',
                            content='我之前问过你哪些问题，你能总结出来吗'),
            ])
        tools = AsyncMock()
        agent = AgenticMemory(self.db, tools)
        token = principal_context.set(self.actor)
        try:
            result = await agent.process({'session_id': self.session_id, 'user_message_id': 'q-current',
                'messages': [HumanMessage(content='我之前问过你哪些问题，你能总结出来吗')]})
        finally:
            principal_context.reset(token)
        self.assertTrue(result['memory_handled'])
        self.assertEqual(result['memory_trace']['stop_reason'], 'conversation_history')
        text = result['sub_results']['memory_agent']
        self.assertIn('退款政策', text)
        self.assertIn('耳机能退款吗', text)
        self.assertNotIn('当前这条消息', text)
        self.assertNotIn('其他用户', text)
        self.assertNotIn('总结出来吗', text)
        self.assertFalse(tools.call_read.await_args_list)
        token = principal_context.set(self.actor)
        try:
            insight = await agent.process({'session_id': self.session_id, 'user_message_id': 'q-current',
                'messages': [HumanMessage(content='针对这些天我问过你的问题，你认为我是怎么样的人')]})
        finally:
            principal_context.reset(token)
        self.assertTrue(insight['memory_handled'])
        self.assertEqual(insight['memory_trace']['stop_reason'], 'conversation_history_analysis')
        self.assertEqual(len(insight['memory_history']), 2)
        self.assertTrue(any('退款政策' in item for item in insight['memory_history']))
        self.assertFalse(any('其他用户' in item for item in insight['memory_history']))
        self.assertEqual(insight['sub_results'], {})

    async def test_natural_question_history_phrasings_and_business_questions(self):
        from smart_cs.db.models import ChatMessage
        phrasings = [
            '我一共问过你哪些问题你还记得吗',
            '你记得我问过什么吗',
            '还记得我之前问过哪些问题吗',
            '我们聊过什么',
            '还记得之前的问题吗',
        ]
        async with self.db.sessions.begin() as s:
            s.add(ChatSession(id='other-session', user_id=self.other, title='Other', source='authenticated_chat'))
            await s.flush()
            rows = [
                ChatMessage(id='q-old-1', session_id=self.session_id, user_id=self.owner, sequence=1, role='user',
                            content='我之前问过退款政策。'),
                ChatMessage(id='q-old-2', session_id=self.session_id, user_id=self.owner, sequence=2, role='user',
                            content='我的耳机能退款吗？'),
                ChatMessage(id='q-other', session_id='other-session', user_id=self.other, sequence=1, role='user',
                            content='其他用户的隐私问题'),
            ]
            for index, phrasing in enumerate(phrasings, start=3):
                rows.append(ChatMessage(id=f'q-current-{index}', session_id=self.session_id, user_id=self.owner,
                                        sequence=index, role='user', content=f'当前消息{index}：{phrasing}'))
            s.add_all(rows)
        tools = AsyncMock()
        agent = AgenticMemory(self.db, tools)
        for index, phrasing in enumerate(phrasings, start=3):
            token = principal_context.set(self.actor)
            try:
                result = await agent.process({'session_id': self.session_id,
                    'user_message_id': f'q-current-{index}', 'messages': [HumanMessage(content=phrasing)]})
            finally:
                principal_context.reset(token)
            self.assertTrue(result['memory_handled'], phrasing)
            self.assertEqual(result['memory_trace']['stop_reason'], 'conversation_history', phrasing)
            text = result['sub_results']['memory_agent']
            self.assertIn('退款政策', text, phrasing)
            self.assertIn('耳机能退款吗', text, phrasing)
            self.assertNotIn('其他用户', text, phrasing)
            self.assertNotIn(f'当前消息{index}', text, phrasing)
        self.assertFalse(tools.call_read.await_args_list)
        for question in ('退款政策是什么？', '你好，我想退货', '我的工单进度', '我的退款怎么申请',
                         '请问过期商品能退吗', '请问过期商品是什么政策', '你记得我的退款政策吗'):
            token = principal_context.set(self.actor)
            try:
                result = await agent.process({'session_id': self.session_id,
                    'messages': [HumanMessage(content=question)]})
            finally:
                principal_context.reset(token)
            self.assertFalse(result['memory_handled'], question)

    async def test_owner_can_forget_a_summary_without_touching_other_users(self):
        from smart_cs.memory.ledger import forget_summary, summaries
        from smart_cs.db.models import ChatSession
        async with self.db.sessions.begin() as s:
            s.add_all([ChatSession(id='sum-owner-s', user_id=self.owner, title='o'),
                       ChatSession(id='sum-other-s', user_id=self.other, title='x')])
            await s.flush()
            own = await change_profile(s, self.owner, 'reply_style', 'concise', date(2026, 11, 1), 'forget-own')
            other = await change_profile(s, self.other, 'reply_style', 'detailed', date(2026, 11, 1), 'forget-other')
        async with self.db.sessions.begin() as s:
            from smart_cs.db.models import MemorySummary
            s.add(MemorySummary(event_id=own.id, user_id=self.owner, session_id='sum-owner-s', topic='policy', status='completed', recorded_at=own.recorded_at))
            s.add(MemorySummary(event_id=other.id, user_id=self.other, session_id='sum-other-s', topic='ticket', status='completed', recorded_at=other.recorded_at))
        async with self.db.sessions.begin() as s:
            with self.assertRaises(ApplicationError):
                await forget_summary(s, self.owner, other.id)
        async with self.db.sessions.begin() as s:
            result = await forget_summary(s, self.owner, own.id)
            self.assertEqual(result['forgotten'], own.id)
        async with self.db.sessions() as s:
            self.assertEqual(await summaries(s, self.owner), [])
            self.assertEqual(len(await summaries(s, self.other)), 1)

    def test_explicit_profile_commands_and_history_budget(self):
        self.assertIsNone(profile_command('这次回答简短一些'))
        self.assertEqual(profile_command('请记住：从 2027-01-01 起，回复风格为简短'),
                         ('reply_style', 'concise', date(2027, 1, 1)))
        self.assertEqual(profile_command('请记住：从 2027-02-30 起，回复风格为简短'), 'invalid_date')
        messages = [HumanMessage(content='超' * 2000), AIMessage(content='最近回复'), HumanMessage(content='当前问句')]
        query, history = latest_user_turn(messages)
        self.assertEqual(query, '当前问句')
        self.assertEqual([message.content for message in history], ['最近回复'])
