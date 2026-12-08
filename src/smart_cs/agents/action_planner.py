"""Typed business planning for the live Agent; legacy offline demos stay separate."""
import json
import re
from decimal import Decimal
from pydantic import ValidationError
from langchain_core.messages import HumanMessage,SystemMessage
from smart_cs.schemas.actions import ActionPlan,decode_plan
from smart_cs.schemas.orders import OrderFacts,RefundEligibility
from smart_cs.agents.context import bounded_history
from smart_cs.agents.references import RESOURCE_BY_TOOL, bind_reference, scoped_references, remember_tool_result
from smart_cs.services.actions import format_plan
from smart_cs.services.orders import format_order
from smart_cs.services.access import principal_context
from smart_cs.semantic.catalog import enabled as semantic_enabled
from smart_cs.semantic.resolver import amounts_in, has_literal, is_explicitly_read_only
from smart_cs.schemas.errors import ApplicationError
from smart_cs.observability.models import invoke_model
from smart_cs.prompts import get_prompt_text
from smart_cs.tracing.otel_config import trace_agent_call

PLANNER_PROMPT = get_prompt_text("action_planner", "system")

MY_TICKET_LIST = re.compile(
    r'\s*(?:请\s*)?(?:(?:帮|为)我\s*)?(?:只|仅)?(?:列出|查看|查询)\s*'
    r'(?:我(?:自己)?(?:名下|的|所有)?(?:的)?|本人(?:名下)?(?:的)?)\s*'
    r'(?:所有)?工单(?:列表)?[。！!？?\s]*'
)
EXPLICIT_ORDER_REQUEST = re.compile(
    r'^\s*(?:为)?(?:本人|我(?:的)?)?订单\s+[A-Za-z0-9_-]+\s*[,，]?\s*'
    r'(?:申请|登记|提交|创建|办理)'
)


def format_ticket_list(data):
    tickets = data['tickets']
    rows = '\n'.join(f"{t['ticket_id']} · {t['status']} · {t['summary']}" for t in tickets)
    return f"已授权工单列表：\n\n{rows}\n\n共 {data['total']} 条；本页 {len(tickets)} 条。" if rows else f"本页没有工单，共 {data['total']} 条。"


def format_ticket_events(data):
    rows='\n'.join(f"{e['event_type']} · {e['created_at']} · {e['note']}" for e in data['events'])
    return '工单事件记录：\n\n'+rows if rows else '本页没有工单事件记录。'


def explicit_amounts(messages):
    return amounts_in(str(message.content) for message in messages if isinstance(message, HumanMessage))


@trace_agent_call('ticket_action_plan')
async def plan_turn(llm,service,state,query,history,*,references=None):
    identity=principal_context.get()
    if identity is None or not identity.authenticated:raise ApplicationError('UNAUTHENTICATED','计划需要服务端认证身份。',401)
    refs = scoped_references(state) if references is None else references
    suggested = (state.get('task_proposal') or {}).get('tasks') or []
    operation = suggested[0] if len(suggested) == 1 else (state.get('intent_details') or {}).get('secondary')
    operation = {'ticket_progress': 'ticket_query', 'refund_eligibility': 'order_eligibility'}.get(operation, operation)
    kind = RESOURCE_BY_TOOL.get(operation)
    pointed, resource = bind_reference(refs, kind, query) if kind else (False, None)
    clarification = '请提供或选择本次要查询的订单号或工单号，以便核验最新状态。'
    if pointed and not resource:
        return {}, {'action':'clarify','reason_code':'RESOURCE_REFERENCE_UNRESOLVED'}, clarification
    if pointed and operation in {'order_query','ticket_query','ticket_events'}:
        plan = ActionPlan(action={'name': operation, 'arguments': {kind + '_id': resource}})
    elif MY_TICKET_LIST.fullmatch(query):
        plan = ActionPlan(action={'name': 'ticket_list', 'arguments': {}})
    else:
        instructions = get_prompt_text("action_planner", "system")+'\nJSON Schema:\n'+json.dumps(ActionPlan.model_json_schema())
        current = json.dumps({'question':query,'intent_suggestion':state.get('intent_details',{})},ensure_ascii=False)
        response=await invoke_model(llm,[SystemMessage(content=instructions),
            *bounded_history(history,current,instructions),HumanMessage(content=current)])
        try:plan=decode_plan(response.content)
        except (ValueError,TypeError,ValidationError):return {},{'action':'clarify','reason_code':'INVALID_ACTION_PLAN'},'计划格式未通过校验。请提供完整订单号或工单号、具体需求；尚未创建或修改工单。'
    call=plan.action;arguments=call.arguments
    # History can explain a request but cannot supply an amount, a command, or
    # permission to choose one resource from several. The current turn binds IDs.
    actual_kind = RESOURCE_BY_TOOL.get(call.name)
    if actual_kind:
        field = actual_kind + '_id'
        used, selected = bind_reference(refs, actual_kind, query, getattr(arguments, field, None))
        if used:
            if not selected:
                return {}, {'action':'clarify','reason_code':'RESOURCE_REFERENCE_UNRESOLVED'}, clarification
            setattr(arguments, field, selected)
    for field in ['order_id','ticket_id']:
        identifier=getattr(arguments,field,None)
        if identifier and not has_literal(identifier,query) and not (actual_kind and used and field == actual_kind + '_id'):
            return {},{'action':'clarify','reason_code':'UNSUPPORTED_MODEL_RESOURCE'},'请明确提供本人订单号或工单号，再继续核验。'
    amount=getattr(arguments,'requested_amount',None)
    amount_sources = [str(m.content) for m in history if isinstance(m, HumanMessage)] if state.get('validated_task_draft') else [query]
    if amount is not None and Decimal(amount) not in amounts_in(amount_sources):
        return {},{'action':'clarify','reason_code':'UNSUPPORTED_MODEL_AMOUNT'},'请明确说明本次申请金额，不能把查询到的可申请上限当作您的申请金额；尚未执行操作。'
    if call.name in {'ticket_create','ticket_transition'}:
        from smart_cs.services.tasks import cancelled, declines_write, wants_write
        explicit_request = not (cancelled(query) or declines_write(query)) and (
            wants_write(query) or EXPLICIT_ORDER_REQUEST.match(query)
            or re.match(r'^(?:(?:给我|为\s*[A-Za-z0-9_-]+)\s*)?(?:申请|登记|提交|创建|关闭|修改)', query)
        )
        if not explicit_request and not state.get('validated_task_draft'):
            return {},{'action':'clarify','reason_code':'READ_INTENT_WRITE_PROPOSAL'},'如需登记或修改工单，请在本轮明确提出申请。'
    read_intent=state.get('intent_details',{}).get('secondary') in {'order_query','refund_eligibility','ticket_query','ticket_progress','ticket_events','ticket_list'} or bool(
        re.search(r'不要.{0,3}(?:创建|新建|修改)|不建单|只读|只(?:查询|查|核验)|仅(?:查询|查|核验)',query))
    if semantic_enabled():
        read_intent = read_intent or is_explicitly_read_only(query)
    if read_intent and call.name in {'ticket_create','ticket_transition'}:
        return {},{'action':'clarify','reason_code':'READ_INTENT_WRITE_PROPOSAL'},'本轮是只读查询，操作计划不能升级为写入。请确认您要查询的订单或工单。'
    result,data=await service.assess(identity,plan,binding=state.get('turn_id') or state.get('run_id'))
    evidence={'action':{'ticket_query':'query','order_eligibility':'refund_eligibility'}.get(call.name,call.name),
        'found':data is not None,'write_blocked':not result.read_only,'action_id':result.action_id,'plan_status':result.status}
    if result.status!='read_ready':return result.model_dump(mode='json'),evidence,format_plan(result)
    result.executed=True
    remember_tool_result(refs, call.name, data, result.parameters, state)
    if call.name in {'order_query','order_eligibility'}:
        if call.name=='order_eligibility':
            eligibility=RefundEligibility.model_validate(data);facts=eligibility.facts
            answer=format_order(facts,eligibility)
            evidence.update(decision=eligibility.decision,maximum_refund_amount=eligibility.maximum_refund_amount,policy_version=eligibility.policy_version)
        elif data:
            facts=OrderFacts.model_validate(data[0]);answer='\n\n---\n\n'.join(format_order(OrderFacts.model_validate(row)) for row in data)
        else:return result.model_dump(mode='json'),evidence,'当前账号没有找到可查询的订单。'
        evidence.update(order_id=facts.order_id,status=facts.status,fact_version=facts.fact_version)
    elif call.name=='ticket_query':
        evidence.update(ticket_id=data['ticket_id'],status=data['status'])
        answer='\n\n'.join([f"工单号：{data['ticket_id']}",f"状态：{data['status']}",f"摘要：{data['summary']}",
            f"版本：{data['version']}",'查询依据：已授权的服务工单记录。工单状态不代表退款已审批或到账。'])
    elif call.name=='ticket_list':
        tickets = data['tickets']
        evidence.update(total=data['total'], tickets=[{'ticket_id': t['ticket_id'], 'status': t['status']} for t in tickets])
        answer = format_ticket_list(data)
    else:answer=format_ticket_events(data)
    return result.model_dump(mode='json'),evidence,answer
