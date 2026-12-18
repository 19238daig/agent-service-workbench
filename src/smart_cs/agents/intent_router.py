"""Classify the current user turn and extract routing metadata."""
from __future__ import annotations

from smart_cs.prompts import get_prompt_text

from dataclasses import dataclass,field
from enum import Enum
import math
import json
import logging
from smart_cs.schemas.tasks import Slots, TaskProposal, TaskProposalV2, PROTOCOL, PROTOCOL_V2
from smart_cs.semantic.catalog import TICKET_STATUS_LABELS, enabled as semantic_enabled
from smart_cs.semantic.resolver import ambiguous_intent, is_explicitly_read_only, resolve
import re
from typing import Any

from langchain_core.messages import BaseMessage, HumanMessage, SystemMessage
from langchain_openai import ChatOpenAI

from smart_cs.agents.context import bounded_history, latest_user_turn, record_model
from smart_cs.agents.references import prepare_references, reference_hint
from smart_cs.agents.json_output import parse_json_object
from smart_cs.tracing.otel_config import trace_agent_call
from smart_cs.observability.models import invoke_model
from smart_cs.replies import server_time_line, social_reply


class IntentCategory(str, Enum):
    CONSULTATION = "consultation"
    COMPLAINT = "complaint"
    TRANSACTION = "transaction"
    ACCOUNT = "account"
    COMPLIANCE = "compliance"
    UNKNOWN = "unknown"


@dataclass
class IntentResult:
    primary_intent: IntentCategory
    secondary_intent: str
    confidence: float
    entities: dict[str, str]
    suggested_agent: str
    tasks: list[str]=field(default_factory=list)
    slots: dict=field(default_factory=dict)
    clarification: str | None = None
    clauses: dict[str,str] = field(default_factory=dict)
    fallback_reply: str | None = None


V2_SCHEMA_EXAMPLES = (
    ('请解释换货运费，再查询订单 ORDER-A-123 的实付金额。',
     {'primary_intent': 'consultation', 'secondary_intent': 'shipping_policy', 'confidence': 0.96,
      'suggested_agent': 'ticket_handler', 'tasks': ['policy_lookup', 'order_query'],
      'slots': {'order_id': 'ORDER-A-123'},
      'clauses': {'policy_lookup': '请解释换货运费', 'order_query': '再查询订单 ORDER-A-123 的实付金额'}}),
    ('为订单 ORDER-A-123 创建退款工单，金额80元，摘要为退货退款，原因为尺寸不合适。',
     {'primary_intent': 'transaction', 'secondary_intent': 'ticket_create', 'confidence': 0.98,
      'suggested_agent': 'ticket_handler', 'tasks': ['ticket_create'],
      'slots': {'order_id': 'ORDER-A-123', 'type': 'refund', 'requested_amount': '80.00',
                'summary': '退货退款', 'details': '尺寸不合适'},
      'clauses': {'ticket_create': '为订单 ORDER-A-123 创建退款工单，金额80元，摘要为退货退款，原因为尺寸不合适'}}),
)


def _legacy_intent_prompt(base: str) -> str:
    return (base
        + '\n任务提案必须满足以下 JSON Schema（其中 $defs.Slots 是 slots 的字段约束）：\n' + json.dumps(TaskProposal.model_json_schema(), ensure_ascii=False)
        + '\n工单状态：' + '；'.join(f'{label}={code}' for code, label in TICKET_STATUS_LABELS.items()) + '。'
        + '\n状态变更只需要 slots.ticket_id、target_status、expected_version、reason；不要把 ticket_transition 或 resolved 填进 slots.type。没有明确提供的其他槽位请省略或填 null。expected_version 是 JSON 整数，不是字符串。')


def _v2_intent_prompt(base: str) -> str:
    rules = base.split('路由规则：', 1)[1]
    return (
        '你是电商售后意图识别 Agent，只分类最后一条用户消息。返回一个可解析的 JSON 对象。'
        'primary_intent 取 consultation、complaint、transaction、account、compliance 或 unknown 之一。'
        'suggested_agent 取 knowledge_rag、ticket_handler 或 compliance_checker 之一。'
        'secondary_intent 是字符串，confidence 是 0 到 1 的数字，entities 可省略。'
        '\n路由规则：' + rules +
        '\n列出多张工单用 ticket_list，单张处理记录用 ticket_events，详情用 ticket_query。'
        'tasks 的每个元素只能是一个具体枚举字符串。slots 直接填标量值，不能复制 JSON Schema。'
        '创建工单时，用户给出的原因或补充说明填 details，摘要填 summary；'
        '只有变更已有工单状态才用 reason。回复补充说明时也沿用实体动作对应的字段。'
        'type 仅可为 refund、complaint 或 general，无法确定的字段省略。'
        '每项在 clauses 中附本轮原文中唯一可定位的完整连续子句，保留否定、条件和主语。'
        '\n示例（概念和编号以用户当前消息为准）：\n' +
        '\n'.join(question + '\n' + json.dumps(proposal, ensure_ascii=False)
                  for question, proposal in V2_SCHEMA_EXAMPLES) +
        '\n任务提案 JSON Schema：\n' + json.dumps(TaskProposalV2.model_json_schema(), ensure_ascii=False)
    )


FALLBACK_REPLY_RULE = (
    '\n如果 primary_intent=unknown 且问题与电商售后、订单、退款、工单无关或属于日常闲聊/通用问题，'
    '可在同一 JSON 中额外返回 fallback_reply 字段：一条不超过100字的热情、亲切、像真实电商客服一样的简体中文答复；语气自然礼貌，可自然使用 1–2 个贴合语境的 emoji（不要堆砌），但不要用 emoji 替代文字。'
    '一般常识、历史、地理、科学、语言学习等稳定知识问题应直接给出简短有用的回答；'
    '对可能变化的公开事实（如现任领导人、政策、价格、赛程、实时新闻）可基于已知信息回答并注明可能不是最新，无法确认时不要编造。'
    '日期、星期、当前时间问题直接使用下方提供的服务器当前时间回答。'
    '无法访问外部数据的实时天气、实时行情等应说明无法获取实时信息，并建议查看官方或权威渠道。'
    '不提供医疗诊断、法律意见、金融投资建议等高风险专业建议；不索取或复述密码、验证码、身份证、银行卡；'
    '不声称已创建工单、已退款、已联系人工或执行任何操作；不承诺收益或退款到账；不输出URL、HTML、Markdown链接或联系方式；'
    '不提供违法、危险、自伤、仇恨或色情内容。若问题可能涉及售后业务但信息不足，不要猜测政策、订单、金额或办理结果，'
    '可用 fallback_reply 简短请用户补充具体需求、订单号或工单号。'
)


def intent_instructions(protocol: str = PROTOCOL) -> str:
    """Build instructions for the active prompt version at call time."""
    base = get_prompt_text("intent_router", "system")
    prompt = _v2_intent_prompt(base) if protocol == PROTOCOL_V2 else _legacy_intent_prompt(base)
    return prompt + FALLBACK_REPLY_RULE + '\n' + server_time_line()


INTENT_SYSTEM_PROMPT = intent_instructions(PROTOCOL)
V2_PROMPT = intent_instructions(PROTOCOL_V2)


class IntentRouterAgent:
    def __init__(self, llm: ChatOpenAI, database=None):
        self.database = database
        self.llm = llm

    @trace_agent_call("intent_router")
    async def classify(self, user_message: str, history: list[BaseMessage] | None = None, protocol: str = PROTOCOL,
                       references: str = '') -> IntentResult:
        instructions = intent_instructions(protocol)
        if references:
            instructions += '\n当前会话业务指代由服务器核验。' + references + '。无需推断资源编号。'
        response = await invoke_model(self.llm, [
            SystemMessage(content=instructions),
            *bounded_history(history or [], user_message, instructions),
            HumanMessage(content=f"请分类这条最新用户消息：{user_message}"),
        ])
        try:
            result = parse_json_object(response.content)
        except ValueError:
            result = {}

        try:
            primary = IntentCategory(result.get("primary_intent", "unknown"))
        except (ValueError, TypeError):
            primary = IntentCategory.UNKNOWN
        raw_confidence = result.get("confidence", 0)
        try:
            confidence = float(raw_confidence) if not isinstance(raw_confidence, bool) else 0.0
        except (ValueError, TypeError):
            confidence = 0.0
        if not math.isfinite(confidence) or not 0 <= confidence <= 1:
            confidence = 0.0

        route = result.get("suggested_agent", "knowledge_rag")
        if not isinstance(route, str) or route not in {"knowledge_rag", "ticket_handler", "compliance_checker"}:
            route, confidence = "knowledge_rag", 0.0
        secondary = result.get("secondary_intent", "unknown")
        if not isinstance(secondary, str):
            secondary = "unknown"
        raw_entities = result.get("entities", {})
        entities = {
            str(key): str(value) for key, value in raw_entities.items()
            if isinstance(value, (str, int, float)) and not isinstance(value, bool)
        } if isinstance(raw_entities, dict) else {}
        tasks=[];slots={};clauses={}
        clarification = None
        if 'tasks' in result or 'slots' in result:
            try:
                if protocol == PROTOCOL_V2 and result.get('tasks'):
                    from smart_cs.semantic.resolver import normalize_status_field
                    proposal = TaskProposalV2.model_validate({
                        'tasks': result['tasks'], 'slots': normalize_status_field(result.get('slots', {}), 'target_status'),
                        'clauses': result.get('clauses', {}),
                    })
                    if len(set(proposal.tasks)) != len(proposal.tasks) or set(proposal.clauses) - set(proposal.tasks):
                        raise ValueError('Invalid v2 task proposal')
                    tasks,slots,clauses=proposal.tasks,proposal.slots.model_dump(exclude_none=True),proposal.clauses
                elif semantic_enabled():
                    resolved = resolve({'tasks': result.get('tasks'), 'slots': result.get('slots', {})})
                    tasks, slots = resolved.tasks, resolved.slots.model_dump(exclude_none=True)
                elif result.get('tasks') in (None,[]):
                    slots=Slots.model_validate(result.get('slots',{})).model_dump(exclude_none=True)
                else:
                    proposal=TaskProposal.model_validate({'tasks':result['tasks'],'slots':result.get('slots',{})})
                    if len(set(proposal.tasks))!=len(proposal.tasks):raise ValueError()
                    tasks=proposal.tasks;slots=proposal.slots.model_dump(exclude_none=True)
            except (ValueError,TypeError) as error:
                fields=[{'field':'.'.join(str(part) if isinstance(part,int) or part in {'tasks','slots','order_id','ticket_id','requested_amount','type','priority','summary','details','target_status','expected_version','reason'} else '<extra>' for part in item['loc']),'type':item['type']} for item in error.errors()[:5]] if hasattr(error,'errors') else [{'type':type(error).__name__}]
                logging.getLogger(__name__).warning('Intent proposal rejected: %s',fields)
                primary=IntentCategory.UNKNOWN;confidence=0.0
        if semantic_enabled() and primary != IntentCategory.COMPLIANCE and route != 'compliance_checker':
            clarification = ambiguous_intent(user_message)
            if clarification:
                primary, confidence, tasks, slots = IntentCategory.UNKNOWN, 0.0, [], {}
            elif is_explicitly_read_only(user_message) and '政策' in user_message and not any(
                task in {'order_query', 'order_eligibility', 'ticket_query', 'ticket_list', 'ticket_events'} for task in tasks
            ):
                route, tasks = 'knowledge_rag', ['policy_lookup']
        if not tasks and primary!=IntentCategory.COMPLIANCE and re.search(r'先.{0,150}(?:再|然后|接着).{0,150}(?:申请|登记|创建|关闭|办理)',user_message):
            primary=IntentCategory.UNKNOWN;confidence=0.0
        raw_fallback=result.get('fallback_reply')
        fallback_reply=(raw_fallback.strip() if isinstance(raw_fallback,str) else None)
        if not fallback_reply or not (primary==IntentCategory.UNKNOWN or confidence<0.5) or tasks or len(fallback_reply)>300:
            fallback_reply=None
        return IntentResult(primary, secondary, confidence, entities, route,tasks,slots,clarification,clauses,fallback_reply)

    @trace_agent_call("intent_router_process")
    async def process(self, state: dict[str, Any]) -> dict[str, Any]:
        query, history = latest_user_turn(state.get("messages", []))
        social = social_reply(query) if query else None
        refs = {} if social else await prepare_references(state, self.database, query)
        if social:
            result = IntentResult(IntentCategory.UNKNOWN, "social", 0.0, {}, "knowledge_rag", clarification=social)
        elif query:
            result = await self.classify(query, history, state.get('task_protocol', PROTOCOL), reference_hint(refs, query))
        else:
            result = IntentResult(IntentCategory.UNKNOWN, "unknown", 0.0, {}, "knowledge_rag")
        clarify = result.clarification or result.fallback_reply
        details = {
            "primary": result.primary_intent.value,
            "secondary": result.secondary_intent,
            "confidence": result.confidence,
            "entities": result.entities,
            "suggested_agent": result.suggested_agent,
            'tasks':result.tasks,
            **({'clarification': clarify} if clarify else {}),
            **({'fast_path': 'social'} if social else {}),
        }
        return {
            **state,
            'resource_references': refs,
            "intent": result.suggested_agent,
            "intent_details": details,
            'task_proposal':{'tasks':result.tasks,'slots':result.slots, **({'clauses':result.clauses} if state.get('task_protocol')==PROTOCOL_V2 else {})},
            'task_plan':state.get('task_plan',{}) if (state.get('task_plan') or {}).get('status')=='needs_information' else {},
            "sub_results": {"intent_router": details},
            # A new turn replaces the previous turn's execution path.
            "agent_steps": ["intent_router"],
            "agent_models": record_model(state, "intent_router", self.llm, reset=True),
            "current_agent": "intent_router",
        }
