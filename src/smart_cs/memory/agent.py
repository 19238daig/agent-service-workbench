"""Bounded evidence-gathering Agent for cross-session customer service follow-up."""
import asyncio
from datetime import date, timedelta
import re

from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from smart_cs.agents.context import latest_user_turn
from smart_cs.agents.references import remember_tool_result, scoped_references
from smart_cs.memory.ledger import (
    POLICY_VERSION, STYLE_NAMES, event_by_key, profile_at, profile_command, session_metadata, summaries,
)
from smart_cs.db.models import ChatMessage, utcnow
from smart_cs.schemas.errors import ApplicationError
from smart_cs.schemas.tickets import ACTIVE_TICKET_STATUSES
from smart_cs.semantic.catalog import READ_TOOLS, TICKET_STATUS_LABELS
from smart_cs.services.access import principal_context

PREVIOUS_TICKET = re.compile(
    r'\s*(?:请问|请)?(?:帮我)?(?:继续跟进|跟进|追踪|看看|查一下|查询|查看)?(?:我)?'
    r'(?:之前|上次|最近|以前)(?:的)?(?:那(?:一)?张(?:的)?(?:售后工单|工单)?|售后工单|工单)'
    r'(?:现在)?(?:怎么样了|怎么样|进展如何|进度如何|进度|状态如何|的状态|是什么状态|什么状态|处理到哪了|有进展吗|呢)?[。？?！!\s]*'
)
ACTIVE_TICKETS = re.compile(
    r'\s*(?:请问|请)?(?:帮我)?(?:看看|查一下|列出|查询|查看)?(?:我(?:名下|的)?)?(?:现在|目前|接下来)?'
    r'(?:还有(?:哪些|什么)(?:售后)?工单(?:没(?:有)?(?:处理完|办结|完成)|在处理中)?'
    r'|(?:(?:有)?(?:哪些|什么))?(?:在办|待跟进|需要跟进|正在处理|未(?:完成|办结)|没处理完)的?(?:售后)?工单(?:还有哪些|有哪些)?'
    r'|(?:有)?(?:哪些|什么)(?:售后)?工单(?:还)?(?:没(?:有)?(?:处理完|办结|完成)|在处理中|需要跟进)'
    r'|(?:该|要|需要)?跟进哪些(?:售后)?工单)'
    r'[。？?！!\s]*'
)
STYLE_QUESTION = re.compile(
    r'\s*(?:请)?(?:查询|查看|告诉我)?\s*(?:以|按|截至|在)?\s*(\d{4}-\d{2}-\d{2}|今天)?\s*'
    r'(?:生效的|的)?(?:我(?:的)?)?回复风格(?:是什么|是怎样的)?[。？?！!\s]*'
)
GREETING = re.compile(r'\s*(?:你好|您好)[。！!\s]*')
QUESTION_HISTORY = re.compile(
    r'(?:我|我们)?(?:之前|以前|刚才|最近|刚刚|历史|前面|这些天|这几天).{0,10}(?:问过|提问过|聊过|说过).{0,16}(?:哪些|什么|啥|问题|内容)?'
    r'|(?:总结|回顾|梳理|整理)(?:一下)?(?:我们的|我的)?(?:之前|刚才|最近|历史|前面|这些天|这几天).{0,12}(?:对话|聊天|提问|问题)'
    r'|(?:(?:你|您)(?:还)?|还)(?:记得|记不记得|记得到|能记得|知道)(?:我|我们)?(?:之前|以前|刚才|最近|刚刚|历史|前面|这些天|这几天)?(?:一共|总共|都|曾经|问过|提问过|聊过|说过|咨询过|问的|提的).{0,16}(?:哪些|什么|啥|问题|内容)'
    r'|(?:(?:你|您)(?:还)?|还)(?:记得|记不记得|记得到|能记得)(?:我|我们)?(?:之前|以前|刚才|最近|刚刚|这些天|这几天)?(?:的)?(?:问题|提问|话|聊天)(?:吗|呢|嘛)?'
    r'|(?:我|我们)?(?:一共|总共|都|曾经)?(?:问过|提问过|咨询过)(?:你|您)(?:哪些|什么|啥|多少|几个).{0,12}(?:问题|内容)?'
    r'|(?:我|我们)(?:一共|总共|都)?(?:问过|提问过)(?:哪些|什么|啥)(?:问题|内容)?'
    r'|(?:我们|咱们)(?:之前|以前|刚才|最近|刚刚)?(?:聊过|说过|讨论过)(?:哪些|什么|啥)(?:话题|问题|内容)?'
    r'|(?:一共|总共|都)(?:问过|提问过|聊过)(?:你)?(?:哪些|什么|啥)(?:问题|内容)?'
)
HISTORY_INSIGHT = re.compile(
    r'(?:针对|根据|结合|通过|从).{0,24}(?:这些天|这几天|最近|之前|历史|我).{0,24}(?:问过|提问|咨询|对话|聊天|问题).{0,32}'
    r'(?:认为|觉得|分析|评价|判断|印象|总结|看出|什么样|怎么样的人|什么性格)'
    r'|(?:你|您)(?:认为|觉得|看).{0,12}我(?:是|像)?(?:怎么样的人|什么样的人|什么性格|是个怎样的人)'
    r'|(?:分析|评价|总结|说说).{0,10}(?:我的|我最近的)(?:提问|问题|咨询|聊天)'
)
HISTORY_QUESTION = re.compile(r'\s*(?:请)?(?:帮我)?(?:回顾|总结|查看)(?:我)?(?:之前|上次|最近)(?:的|聊过的)?(售后|工单|政策)(?:记录|讨论)?[。？?！!\s]*')
FOLLOW_UP_SKILL = {
    'id': 'ticket_follow_up',
    'version': '2',
    'tool_contract': 'action-plan-v1',
    'tools': ['ticket_query', 'ticket_list'],
    'max_tool_calls': 2,
    'timeout_seconds': 5,
    'trigger': '明确请求跨会话跟进，或已允许主动跟进且在新对话问候',
    'success_criterion': '重新核验上次工单，或按当前账号查询在办工单总数与进展',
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
        follow_up_mode = 'previous' if PREVIOUS_TICKET.fullmatch(query) else 'active' if ACTIVE_TICKETS.fullmatch(query) else None
        try:
            async with asyncio.timeout(FOLLOW_UP_SKILL['timeout_seconds']):
                update = await self.evaluate(identity, state, query, len(messages) == 1, current, follow_up_mode)
        except (TimeoutError, ApplicationError, OSError, SQLAlchemyError):
            if follow_up_mode or STYLE_QUESTION.fullmatch(query) or HISTORY_QUESTION.fullmatch(query) or profile_command(query):
                update = self.answer({}, '现在未能完成记忆核验，请稍后再试。', 'evidence_unavailable',
                                     spec=FOLLOW_UP_SKILL if follow_up_mode else None)
            else:
                update = {'memory_context': {}, 'memory_trace': {'policy': POLICY_VERSION, 'stop_reason': 'evidence_unavailable'},
                          'memory_handled': False}
        if update.get('memory_handled') and (state.get('task_plan') or {}).get('status') != 'needs_information':
            update['task_plan'] = {}
        facts = update.get('ticket_evidence') or {}
        if facts:
            refs = scoped_references(state)
            if ticket_id := facts.get('ticket_id'):
                remember_tool_result(refs, 'ticket_query', facts, {'ticket_id': ticket_id}, state)
            else:
                remember_tool_result(refs, 'ticket_list', facts, {}, state)
            update['resource_references'] = refs
        return update

    async def evaluate(self, identity, state, query, first_turn, current, follow_up_mode):
        user_id = identity.subject_id
        command = profile_command(query)
        style_query = STYLE_QUESTION.fullmatch(query)
        history_query = HISTORY_QUESTION.fullmatch(query)
        conversation_history = bool(QUESTION_HISTORY.search(query))
        history_insight = bool(HISTORY_INSIGHT.search(query))
        async with self.database.sessions() as session:
            profile = await profile_at(session, user_id, current['local_date'])
            style = (profile.get('reply_style') or {}).get('value')
            context = {'reply_style': style} if style else {}
            if conversation_history or history_insight:
                statement = select(ChatMessage).where(
                    ChatMessage.user_id == user_id, ChatMessage.role == 'user',
                    ChatMessage.created_at >= utcnow() - timedelta(days=30))
                current_message = state.get('user_message_id')
                if current_message:
                    statement = statement.where(ChatMessage.id != current_message)
                rows = (await session.scalars(statement.order_by(
                    ChatMessage.created_at.desc(), ChatMessage.id.desc()).limit(10))).all()
                if not rows:
                    return self.answer(context, '亲，当前账号近 30 天暂时没有可供回顾的历史提问哦～有售后问题可以直接告诉我 😊', 'no_conversation_history')
                if history_insight:
                    questions = []
                    for row in rows:
                        excerpt = ' '.join(str(row.content).split())
                        if len(excerpt) > 180:
                            excerpt = excerpt[:177] + '…'
                        questions.append(f'{row.created_at.strftime("%Y-%m-%d")}：{excerpt}')
                    return {'memory_context': context,
                            'memory_trace': {'policy': POLICY_VERSION, 'stop_reason': 'conversation_history_analysis',
                                             'operations': [], 'handled': True, 'source_event_ids': []},
                            'memory_handled': True, 'intent': 'agentic_memory',
                            'memory_history': questions, 'sub_results': {}}
                lines = []
                for row in rows:
                    excerpt = ' '.join(str(row.content).split())
                    if len(excerpt) > 80:
                        excerpt = excerpt[:77] + '…'
                    lines.append(f'- {row.created_at.strftime("%Y-%m-%d")}：{excerpt}')
                return self.answer(context, '亲，您最近向我提问过的内容如下（最多 10 条）😊：\n' + '\n'.join(lines) + '\n\n如果还想继续追问，随时告诉我哦～ 🌷', 'conversation_history')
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
                    line = f"- {entry['recorded_at'][:10]} · {topic_name} · {status}"
                    if entry.get('summary_text'):
                        line += ' · ' + entry['summary_text'][:160]
                    lines.append(line)
                return self.answer(context, '最近相关对话：\n'+'\n'.join(lines), 'history_found',
                                   sources=[entry['event_id'] for entry in entries])
            opted_in = (profile.get('follow_up') or {}).get('value') == 'suggest'
            if not follow_up_mode and not (opted_in and first_turn and GREETING.fullmatch(query)):
                return {'memory_context': context, 'memory_trace': {}, 'memory_handled': False}
            recent = await summaries(session, user_id, topic='ticket', other_than=state['session_id'],
                                     limit=1, with_ticket=True) if follow_up_mode == 'previous' else []
        return await self.follow_up(identity, context, follow_up_mode or 'active', recent)

    async def follow_up(self, identity, context, mode, recent):
        from smart_cs.schemas.actions import PROTOCOL
        spec = FOLLOW_UP_SKILL
        if PROTOCOL != spec['tool_contract'] or not set(spec['tools']) <= READ_TOOLS:
            return self.answer(context, '工单跟进流程需要重新核验。请通过「我的工单」查看当前状态。', 'skill_requires_validation')
        if mode == 'active':
            calls = ['ticket_list']
            result = await self.tools.call_read(identity, 'ticket_list', {'status_group': 'active', 'limit': 10})
            if not result['tickets']:
                return self.answer(context, '当前账号没有在办工单。你可以在「我的工单」查看完整记录。',
                                   'no_pending_ticket', calls, spec=spec)
            tickets = [{'ticket_id': row['ticket_id'], 'status': row['status']} for row in result['tickets']]
            rows = [f"- {row['ticket_id']} · {TICKET_STATUS_LABELS[row['status']]}" for row in tickets]
            text = f"你有 {result['total']} 张在办工单。\n\n" + '\n'.join(rows)
            if result['has_more']:
                text += '\n\n更多在办工单可在「我的工单」查看。'
            return self.answer(context, text, 'active_tickets_found', calls, spec=spec,
                               facts={'total': result['total'], 'tickets': tickets})
        if not recent:
            return self.answer(context, '近 30 天的其他会话里没有找到可定位的工单。请提供工单号。', 'no_evidence', spec=spec)
        entry = recent[0]
        calls = ['ticket_query']
        try:
            ticket = await self.tools.call_read(identity, 'ticket_query', {'ticket_id': entry['ticket_id']})
        except ApplicationError as error:
            if error.status_code not in {403, 404}:
                raise
            return self.answer(context, '暂时无法核验上次的工单。请核对编号或在「我的工单」查看。',
                               'previous_ticket_unavailable', calls, spec=spec)
        sources = [entry['event_id']]
        ticket_id, status = ticket['ticket_id'], ticket['status']
        label = TICKET_STATUS_LABELS.get(status, status)
        next_step = '可在「我的工单」查看处理进展，或提供具体信息继续办理。' if status in ACTIVE_TICKET_STATUSES else '可在「我的工单」查看已有处理结果。'
        text = f'已核验工单 {ticket_id}，当前状态为「{label}」。{next_step}'
        if context.get('reply_style') == 'detailed':
            text += ' 工单状态来自本轮查询，旧对话用于定位工单。'
        return self.answer(context, text, 'live_ticket_verified', calls, sources, spec,
                           {'ticket_id': ticket_id, 'status': status})

    @staticmethod
    def answer(context, text, reason, calls=(), sources=(), spec=None, facts=None):
        trace = {'policy': POLICY_VERSION, 'stop_reason': reason, 'operations': list(calls), 'handled': True,
                 'source_event_ids': list(sources)}
        if spec is not None:
            trace['skill'] = {'id': spec['id'], 'version': spec['version']}
        if facts and facts.get('ticket_id'):
            trace['ticket_id'] = facts['ticket_id']
        return {'memory_context': context, 'memory_trace': trace, 'memory_handled': True,
                'intent': 'agentic_memory', 'sub_results': {'memory_agent': text}, 'ticket_evidence': facts or {}}
