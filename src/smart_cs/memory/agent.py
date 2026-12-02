"""Bounded evidence-gathering Agent for cross-session customer service follow-up."""
import asyncio
from datetime import date
import re

from smart_cs.agents.context import latest_user_turn
from smart_cs.memory.ledger import (
    POLICY_VERSION, STYLE_NAMES, event_by_key, profile_at, profile_command, session_metadata, summaries,
)
from smart_cs.schemas.errors import ApplicationError
from smart_cs.semantic.catalog import READ_TOOLS, TICKET_STATUS_LABELS
from smart_cs.services.access import principal_context

FOLLOW_UP = re.compile(
    r'\s*(?:请)?(?:帮我)?(?:继续跟进|跟进|追踪|看看|查一下)\s*(?:之前|上次|最近|以前)(?:的)?(?:售后)?(?:工单|售后)[。？?！!\s]*'
    r'|\s*(?:我)?(?:现在|接下来)?(?:该|要|需要)?跟进哪些(?:售后)?工单[。？?！!\s]*'
)
STYLE_QUESTION = re.compile(
    r'\s*(?:请)?(?:查询|查看|告诉我)?\s*(?:以|按|截至|在)?\s*(\d{4}-\d{2}-\d{2}|今天)?\s*'
    r'(?:生效的|的)?(?:我(?:的)?)?回复风格(?:是什么|是怎样的)?[。？?！!\s]*'
)
GREETING = re.compile(r'\s*(?:你好|您好)[。！!\s]*')
HISTORY_QUESTION = re.compile(r'\s*(?:请)?(?:帮我)?(?:回顾|总结|查看)(?:我)?(?:之前|上次|最近)(?:的|聊过的)?(售后|工单|政策)(?:记录|讨论)?[。？?！!\s]*')
ACTIVE = frozenset({'created', 'processing', 'pending_review', 'escalated'})
FOLLOW_UP_SKILL = {
    'id': 'ticket_follow_up',
    'version': '1',
    'tool_contract': 'action-plan-v1',
    'tools': ['ticket_query', 'ticket_list'],
    'max_tool_calls': 2,
    'timeout_seconds': 5,
    'trigger': '明确请求跨会话跟进，或已允许主动跟进且在新对话问候',
    'success_criterion': '向当前账号重新核验工单并报告实时状态，或明确近期没有待跟进工单',
}


class AgenticMemory:
    def __init__(self, database, tools):
        self.database = database
        self.tools = tools

    async def process(self, state):
        identity = principal_context.get()
        if identity is None or not identity.authenticated:
            return {'memory_context': {}, 'memory_trace': {}, 'memory_handled': False}
        messages = state.get('messages', [])
        query, _ = latest_user_turn(messages)
        current = session_metadata(state['session_id'])
        try:
            async with asyncio.timeout(FOLLOW_UP_SKILL['timeout_seconds']):
                return await self.evaluate(identity, state, query, len(messages) == 1, current)
        except (TimeoutError, ApplicationError, OSError):
            if FOLLOW_UP.fullmatch(query) or STYLE_QUESTION.fullmatch(query) or HISTORY_QUESTION.fullmatch(query) or profile_command(query):
                return self.answer({}, '现在未能完成记忆核验，请稍后再试。', 'evidence_unavailable')
            return {'memory_context': {}, 'memory_trace': {'policy': POLICY_VERSION, 'stop_reason': 'evidence_unavailable'},
                    'memory_handled': False}

    async def evaluate(self, identity, state, query, first_turn, current):
        user_id = identity.subject_id
        command = profile_command(query)
        style_query = STYLE_QUESTION.fullmatch(query)
        history_query = HISTORY_QUESTION.fullmatch(query)
        async with self.database.sessions() as session:
            profile = await profile_at(session, user_id, current['local_date'])
            style = (profile.get('reply_style') or {}).get('value')
            context = {'reply_style': style} if style else {}
            if command:
                if command == 'invalid_date':
                    return self.answer(context, '日期格式无效，请使用有效的 YYYY-MM-DD。', 'clarification_required')
                event = await event_by_key(session, user_id, 'profile:' + state.get('user_message_id', ''))
                if event is None:
                    return self.answer(context, '暂时无法确认这项偏好是否保存，请检查个人记忆。', 'evidence_unavailable')
                if event.fact_key == 'follow_up':
                    label = '主动提示' if event.payload['value'] == 'suggest' else '仅在询问时提示'
                    text = f'工单跟进偏好已保存为「{label}」。'
                else:
                    text = f"回复风格偏好已保存为「{STYLE_NAMES[event.payload['value']]}」，自 {event.valid_from} 起生效。"
                return self.answer(context, text, 'preference_saved', sources=[event.id])
            if style_query:
                raw_date = style_query.group(1)
                try:
                    day = date.fromisoformat(raw_date) if raw_date and raw_date != '今天' else current['local_date']
                except ValueError:
                    return self.answer(context, '请提供有效日期，例如 2027-01-01。', 'clarification_required')
                fact = (await profile_at(session, user_id, day, field='reply_style')).get('reply_style')
                if not fact or not fact['value']:
                    return self.answer(context, f'{day} 没有生效的回复风格偏好。', 'no_evidence')
                text = f"{day} 生效的回复风格为「{STYLE_NAMES[fact['value']]}」，该版本自 {fact['valid_from']} 起生效。"
                return self.answer(context, text, 'preference_found', sources=[fact['event_id']])
            if history_query:
                topic = 'policy' if history_query.group(1) == '政策' else 'ticket'
                entries = await summaries(session, user_id, topic=topic, other_than=state['session_id'])
                if not entries:
                    return self.answer(context, '近 30 天暂未找到此主题的对话摘要。', 'no_evidence')
                topic_name = '政策咨询' if topic == 'policy' else '工单咨询'
                lines = []
                for entry in entries:
                    status = {'completed': '已答复', 'waiting_approval': '曾等待确认'}.get(entry['status'], '有记录')
                    lines.append(f"- {entry['recorded_at'][:10]} · {topic_name} · {status}")
                return self.answer(context, '最近相关对话：\n'+'\n'.join(lines), 'history_found',
                                   sources=[entry['event_id'] for entry in entries])
            opted_in = (profile.get('follow_up') or {}).get('value') == 'suggest'
            if not FOLLOW_UP.fullmatch(query) and not (opted_in and first_turn and GREETING.fullmatch(query)):
                return {'memory_context': context, 'memory_trace': {}, 'memory_handled': False}
            recent = await summaries(session, user_id, topic='ticket', other_than=state['session_id'])
        return await self.follow_up(identity, context, recent)

    async def follow_up(self, identity, context, recent):
        from smart_cs.schemas.actions import PROTOCOL
        spec = FOLLOW_UP_SKILL
        if PROTOCOL != spec['tool_contract'] or not set(spec['tools']) <= READ_TOOLS:
            return self.answer(context, '工单跟进流程需要重新核验。请通过「我的工单」查看当前状态。', 'skill_requires_validation')
        calls = []
        sources = []
        ticket = None
        entry = next((row for row in recent if row['ticket_id']), None)
        if entry:
            calls.append('ticket_query')
            try:
                ticket = await self.tools.call_read(identity, 'ticket_query', {'ticket_id': entry['ticket_id']})
                sources.append(entry['event_id'])
            except ApplicationError as error:
                if error.status_code not in {403, 404}:
                    raise
        if ticket is None:
            calls.append('ticket_list')
            result = await self.tools.call_read(identity, 'ticket_list', {'limit': 10})
            ticket = next((row for row in result['tickets'] if row['status'] in ACTIVE), None)
        if ticket is None:
            return self.answer(context, '最近的本人记录中未找到待跟进工单。你可以在「我的工单」查看完整记录。',
                               'no_pending_ticket', calls, sources, spec)
        ticket_id, status = ticket['ticket_id'], ticket['status']
        label = TICKET_STATUS_LABELS.get(status, status)
        next_step = '可在「我的工单」查看处理进展，或提供具体信息继续办理。' if status in ACTIVE else '可在「我的工单」查看已有处理结果。'
        text = f'已核验工单 {ticket_id}，当前状态为「{label}」。{next_step}'
        if context.get('reply_style') == 'detailed':
            text += ' 工单状态来自本轮查询，旧对话用于定位工单。' if sources else ' 工单来自当前账号的最近记录。'
        return self.answer(context, text, 'live_ticket_verified', calls, sources, spec,
                           {'ticket_id': ticket_id, 'status': status})

    @staticmethod
    def answer(context, text, reason, calls=(), sources=(), spec=None, facts=None):
        trace = {'policy': POLICY_VERSION, 'stop_reason': reason, 'operations': list(calls), 'handled': True,
                 'source_event_ids': list(sources)}
        if spec is not None:
            trace['skill'] = {'id': spec['id'], 'version': spec['version']}
        if facts:
            trace['ticket_id'] = facts['ticket_id']
        return {'memory_context': context, 'memory_trace': trace, 'memory_handled': True,
                'intent': 'agentic_memory', 'sub_results': {'memory_agent': text}, 'ticket_evidence': facts or {}}
