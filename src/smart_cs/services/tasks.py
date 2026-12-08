"""Bounded deterministic scheduling; the router proposes tasks, never authority."""
import re
from uuid import uuid4
from langchain_core.messages import HumanMessage
from smart_cs.schemas.tasks import TaskPlan,TaskPlanV2,Task,Slots,PROTOCOL,PROTOCOL_V2,parse_task_plan
from smart_cs.semantic.task_sources import compile_tasks, CONDITIONAL, TICKET_ID, REFERENCE
from smart_cs.schemas.actions import ActionPlan
from smart_cs.schemas.orders import OrderFacts,RefundEligibility
from smart_cs.agents.action_planner import plan_turn
from smart_cs.semantic.catalog import SLOT_LABELS, enabled as semantic_enabled
from smart_cs.semantic.resolver import ResolutionContext, bind_slots, has_literal, is_explicitly_read_only, required_fields, resolve
from smart_cs.agents.context import latest_user_turn,append_step,record_model
from smart_cs.agents.references import RESOURCE_BY_TOOL, bind_reference, remember_tool_result, scoped_references
from smart_cs.services.actions import format_plan
from smart_cs.services.orders import format_order
from smart_cs.services.access import principal_context
from smart_cs.retrieval.release import policy_notice, policy_task_reason

WRITES={'ticket_create','ticket_transition'}
PRIORITY={'policy_lookup':0,'order_query':1,'order_eligibility':2,'ticket_query':3,'ticket_create':4,'ticket_transition':5}
REFUND_POLICY_QUERY='请依据知识库解释七日无理由退货的适用条件和例外，保留资料来源、条件和适用范围；仅解释政策。'


def policy_query(goal):
    if '自动续费' in goal:return '请依据知识库说明自动续费日期前的消费者提醒要求，保留条件、来源和适用范围。'
    if re.search(r'物流|配送|发货',goal):return '请依据知识库解释配送、发货及物流相关规定，保留来源、条件和适用范围。'
    if re.search(r'退款|退货|七日',goal):return REFUND_POLICY_QUERY
    return '仅解释下列请求涉及的资料政策，不办理业务；保留来源与适用范围：'+goal


def task_policy_query(raw):
    plan = parse_task_plan(raw)
    if plan.protocol == PROTOCOL_V2:
        task = next(t for t in plan.tasks if t.id == plan.active_task_id)
        if task.kind != 'policy_lookup' or plan.goal[task.source.start:task.source.end] != task.source.text:
            raise ValueError('Invalid policy question reference')
        return task.source.text
    return policy_query(plan.goal)


def declines_write(text):
    return (semantic_enabled() and is_explicitly_read_only(text)) or bool(re.search(
        r'(?:不要|不需要|不想|无需|不再).{0,8}(?:创建|申请|登记|修改)|只查|仅查询|只咨询|仅咨询', text
    ))


def wants_write(text):
    if declines_write(text):return False
    return bool(re.search(r'(?:帮我|为我|替我|请|我要|我想|并|然后|再|同时).{0,30}(?:申请|登记|创建|提交|办理|退款|退货|赔偿|关闭|流转|修改)',text))


def cancelled(text):return bool(re.search(r'算了|取消.{0,8}(?:申请|办理|任务)|不要继续|不再申请|先别申请',text))


def sanitized_slots(raw,goal,replies,previous=None):
    context = ResolutionContext(question=goal, replies=replies, previous_slots=previous)
    if semantic_enabled():
        return resolve({'slots': raw}, context).slots
    return bind_slots(Slots.model_validate(raw), context)


def stop(plan,reason):
    plan.status='blocked';plan.active_task_id=None
    for task in plan.tasks:
        if task.status not in {'completed','blocked'}:task.status='blocked';task.reason_code=reason


def missing(task,slots):
    return required_fields(task.kind, slots)


def read_slots(state, plan, task):
    slots = plan.slots.model_copy()
    kind = RESOURCE_BY_TOOL.get(task.kind)
    if not kind:
        return slots, []
    field = kind + '_id'
    clause = task.source.text if plan.protocol == PROTOCOL_V2 else plan.goal
    # A selection in a clarification reply or a same-plan list result takes
    # priority over older conversation pointers.
    value = getattr(slots, field)
    if value and any(has_literal(value, reply) for reply in plan.replies):
        return slots, []
    if kind == 'ticket' and REFERENCE.search(clause) and any(
        t.kind == 'ticket_list' and t.id in task.depends_on and t.status == 'completed' for t in plan.tasks
    ):
        return slots, [] if value else [field]
    pointed, identifier = bind_reference(scoped_references(state), kind, clause, value)
    if pointed:
        setattr(slots, field, identifier)
    return slots, [field] if pointed and not identifier else []


def resolve_ticket_reference(plan,task,prerequisites):
    """Accept a specific selection or a single authorized, fully enumerated result."""
    latest = plan.replies[-1] if plan.replies else ''
    ids = set(TICKET_ID.findall(latest)) or set(TICKET_ID.findall(task.source.text))
    if ids:
        plan.slots.ticket_id = next(iter(ids)) if len(ids)==1 else None
        return
    listed = next((t for t in prerequisites if t.kind=='ticket_list'),None)
    if listed and REFERENCE.search(task.source.text):
        page=listed.result.get('data') or {}
        rows=page.get('tickets') or []
        plan.slots.ticket_id = rows[0]['ticket_id'] if page.get('total')==len(rows)==1 else None
    elif len(set(TICKET_ID.findall(plan.goal)))>1:
        plan.slots.ticket_id=None


def verified_write_condition(task, prerequisites):
    if not CONDITIONAL.search(task.source.text):
        return True
    # Business eligibility is a typed tool result. A cited paragraph alone cannot
    # decide arbitrary user conditions (for example who bears a shipping fee).
    eligible=any(t.kind=='order_eligibility' and (t.result.get('data') or {}).get('decision')=='allowed'
                 for t in prerequisites)
    if not eligible:
        return False
    prefix=re.split(r'(?:就|才|再|帮我|请(?:申请|登记))',task.source.text,maxsplit=1)[0]
    return bool(re.search(r'资格|符合(?:退款|申请|登记|办理)?条件|满足(?:退款|申请)?条件|可以办理',prefix)) and not re.search(
        r'运费|天|日|到账|超过|少于|大于|小于|金额|签收|卖家|承担',prefix)


class TaskOrchestrator:
    def __init__(self,tools,ticket_model):self.tools=tools;self.ticket_model=ticket_model

    async def initialize(self,state):
        query,_=latest_user_turn(state.get('messages',[]));old=state.get('task_plan') or {}
        proposal=state.get('task_proposal') or {};kinds=proposal.get('tasks') or []
        pending=bool(old and old.get('status')=='needs_information')
        readonly=bool(re.search(r'只查|仅查询|只咨询|仅咨询|(?:不要|不需要).{0,8}(?:创建|登记|申请|修改)',query))
        if semantic_enabled():
            readonly = readonly or is_explicitly_read_only(query)
        if pending and readonly and kinds and not any(k in WRITES for k in kinds):pending=False
        if not kinds and not pending:return {'task_plan':{}}
        if not pending and state.get('intent_details',{}).get('confidence',0)<0.5:return {'task_plan':{}}
        identity=principal_context.get()
        if identity is None or not identity.authenticated:return {'task_plan':{}}
        results={};evidence={};notice=''
        if pending:
            plan=parse_task_plan(old)
            if plan.actor_id!=identity.subject_id or plan.session_id!=state['session_id']:
                return {'task_plan':{}}
            if cancelled(query) or readonly:
                stop(plan,'USER_CANCELLED');return {'task_plan':plan.model_dump(),'sub_results':{'task_notice':'已停止这份待补信息的任务计划，尚未提交新的业务操作。'},'action_plan':{}}
            if len(plan.replies)>=6 or plan.steps_used>=plan.max_steps:
                stop(plan,'TASK_BUDGET_EXCEEDED')
                return {'task_plan':plan.model_dump(),'sub_results':{'task_notice':'这份计划已达到处理步数上限，请新建对话明确需求。'},'action_plan':{}}
            plan.replies.append(query);plan.clarification_rounds+=1;plan.steps_used+=1
            plan.slots=sanitized_slots(proposal.get('slots',{}),plan.goal,plan.replies,plan.slots)
            changed=plan.context_hash!=state.get('business_context_fingerprint','')
            plan.context_hash=state.get('business_context_fingerprint','')
            for task in plan.tasks:
                # Recheck time-sensitive/owned business facts on every continuation.
                if changed or task.kind!='policy_lookup' or task.status!='completed':
                    task.status='pending';task.result={};task.reason_code=''
            plan.status='running';plan.missing_fields=[];plan.active_task_id=None
            if changed:notice='相关事实或资料上下文已变化，本轮会重新核验前置任务。'
        else:
            if not kinds:return {'task_plan':{}}
            slots=sanitized_slots(proposal.get('slots',{}),query,[])
            kinds=list(dict.fromkeys(kinds))
            if any(k in WRITES for k in kinds) and not wants_write(query):kinds=[k for k in kinds if k not in WRITES]
            if not kinds:return {'task_plan':{}}
            if len([k for k in kinds if k in WRITES])>1:
                kinds=kinds[:6];bad=True
            else:bad=False
            if state.get('task_protocol') == PROTOCOL_V2:
                message = next(m for m in reversed(state['messages']) if isinstance(m,HumanMessage))
                message_id = state.get('user_message_id') or message.id or state.get('turn_id')
                tasks,reason = compile_tasks(kinds,slots,query,message_id,proposal.get('clauses',{}))
                model = TaskPlanV2
            else:
                if 'ticket_create' in kinds and slots.type=='refund' and 'order_eligibility' not in kinds:kinds.append('order_eligibility')
                if 'ticket_transition' in kinds and 'ticket_query' not in kinds:kinds.append('ticket_query')
                kinds=sorted(kinds,key=lambda k:PRIORITY[k])
                tasks=[Task(id=f't{i+1}',kind=k,depends_on=[f't{i}'] if i else []) for i,k in enumerate(kinds[:6])]
                reason='TASK_SCOPE_TOO_LARGE' if bad or len(kinds)>6 else ''
                model = TaskPlan
            plan=model(id='tp-'+uuid4().hex,actor_id=identity.subject_id,session_id=state['session_id'],
                       context_hash=state.get('business_context_fingerprint',''),goal=query,slots=slots,tasks=tasks)
            if reason:
                stop(plan,reason)
                notice=('请分别说明要查询的政策、订单或工单，以及需要办理的事项。' if reason=='TASK_SOURCE_AMBIGUOUS'
                        else '本轮最多处理六项任务和一项写操作，请分开提出办理请求。')
        for task in plan.tasks:
            if task.status=='completed':
                results[task.id]=task.result.get('text','')
                if task.kind=='policy_lookup':evidence=task.result.get('knowledge_evidence',{})
        if notice:results['task_notice']=notice
        return {'task_plan':plan.model_dump(),'sub_results':results,'knowledge_evidence':evidence,
            'action_plan':{},'agent_steps':append_step(state,'task_initialize')}

    async def dispatch(self,state):
        raw=state.get('task_plan') or {}
        if not raw:return {}
        plan=parse_task_plan(raw);results=dict(state.get('sub_results',{}))
        if plan.protocol == PROTOCOL_V2 and plan.status == 'running':
            self.dispatch_v2(plan,results,state)
            return {'task_plan':plan.model_dump(),'sub_results':results,'agent_steps':append_step(state,'task_dispatch')}
        if plan.status=='running':
            completed={t.id for t in plan.tasks if t.status=='completed'}
            task=next((t for t in plan.tasks if t.status=='pending' and set(t.depends_on)<=completed),None)
            if task is None:
                if all(t.status=='completed' for t in plan.tasks):plan.status='completed'
                else:stop(plan,'TASK_DEPENDENCY_UNSATISFIED')
            elif plan.steps_used>=plan.max_steps:
                stop(plan,'TASK_BUDGET_EXCEEDED');results['task_notice']='本轮已达到处理步数上限，请新建对话继续。'
            else:
                slots,unresolved=read_slots(state,plan,task)
                fields=unresolved or missing(task,slots)
                if fields:
                    task.status='needs_information';plan.status='needs_information';plan.missing_fields=fields
                    results['task_notice']='前面的核验已保留。请补充：'+'、'.join(SLOT_LABELS[k] for k in fields)+'；补齐后仍需确认和必要审批，当前不会创建或修改工单。'
                else:task.status='running';plan.active_task_id=task.id;plan.steps_used+=1
        return {'task_plan':plan.model_dump(),'sub_results':results,'agent_steps':append_step(state,'task_dispatch')}

    @staticmethod
    def dispatch_v2(plan,results,state):
        by_id = {t.id:t for t in plan.tasks}
        for task in plan.tasks:
            if task.status != 'pending':
                continue
            prerequisites = [by_id[i] for i in task.depends_on]
            if any(t.status=='blocked' or t.reason_code=='ORDER_NOT_ELIGIBLE' for t in prerequisites):
                task.status,task.reason_code='blocked','TASK_DEPENDENCY_UNSATISFIED'
                results[task.id]='前置核验未通过，这一项已停止。'
                continue
            if any(t.status!='completed' for t in prerequisites):
                continue
            if task.kind in WRITES and plan.missing_fields:
                continue
            if task.kind in WRITES and not verified_write_condition(task,prerequisites):
                task.status,task.reason_code='blocked','TASK_CONDITION_UNVERIFIED'
                results[task.id]='这一项的办理条件还无法从已核验的业务事实中确定，请明确条件后重新提出申请。'
                continue
            if task.kind in {'ticket_query','ticket_events','ticket_transition'}:
                resolve_ticket_reference(plan,task,prerequisites)
            slots,unresolved=read_slots(state,plan,task)
            fields = unresolved or missing(task,slots)
            if fields:
                task.status,task.reason_code='needs_information','REQUIRED_SLOTS_MISSING'
                plan.missing_fields=list(dict.fromkeys([*plan.missing_fields,*fields]))
                continue
            if plan.steps_used >= plan.max_steps:
                stop(plan,'TASK_BUDGET_EXCEEDED')
                results['task_notice']='本轮已达到处理步数上限，请新建对话继续。'
                return
            task.status='running'
            plan.active_task_id=task.id
            plan.steps_used+=1
            return
        statuses={t.status for t in plan.tasks}
        if 'needs_information' in statuses:
            plan.status='needs_information'
            results['task_notice']='请补充或选择：'+'、'.join(SLOT_LABELS[k] for k in plan.missing_fields)+'。'
        elif statuses=={'completed'}:
            plan.status='completed'
        elif 'completed' in statuses:
            plan.status='partial'
        else:
            plan.status='blocked'

    @staticmethod
    def route(state):
        raw=state.get('task_plan') or {}
        if not raw or raw['status']!='running' or not raw.get('active_task_id'):return 'finish'
        task=next(t for t in raw['tasks'] if t['id']==raw['active_task_id'])
        return 'knowledge_rag' if task['kind']=='policy_lookup' else 'ticket_handler'

    async def business(self,state):
        raw=state.get('task_plan') or {}
        if not raw:return None
        plan=parse_task_plan(raw);task=next(t for t in plan.tasks if t.id==plan.active_task_id)
        slots,unresolved=read_slots(state,plan,task)
        if unresolved:
            raise ValueError('A singular resource must be resolved before using a business tool')
        identity=principal_context.get();data=None;reason='';validation={}
        if plan.protocol == PROTOCOL_V2 and (not identity or not identity.authenticated or identity.subject_id!=plan.actor_id):
            from smart_cs.schemas.errors import ApplicationError
            raise ApplicationError('UNAUTHENTICATED','请重新登录后继续。',401)
        if task.kind in WRITES:
            args=({k:v for k,v in slots.model_dump().items() if k in {'type','order_id','requested_amount','priority','summary','details'}} if task.kind=='ticket_create'
                else {k:v for k,v in slots.model_dump().items() if k in {'ticket_id','target_status','expected_version','reason'}})
            expected=ActionPlan(action={'name':task.kind,'arguments':args})
            # The original human goal/replies remain the provenance for identifiers and money.
            focused='请只为这一项已明确请求的任务提出草稿，不执行。参数必须原样复制，包括summary/details/reason，不得改写：'+expected.model_dump_json()
            history=[HumanMessage(content=s) for s in [plan.goal,*plan.replies]]
            planning={**state,'validated_task_draft':True,'intent_details':{**state.get('intent_details',{}),'secondary':task.kind,'suggested_agent':'ticket_handler'}}
            validation,info,text=await plan_turn(self.ticket_model,self.tools,planning,focused,history)
            if not validation or validation['tool']!=task.kind or validation['parameters']!=expected.action.arguments.model_dump(mode='json'):
                validation={};reason='TASK_ACTION_MISMATCH';text='动作计划与已收集的信息不一致，本轮未继续办理。'
        else:
            args={'order_id':slots.order_id} if task.kind in {'order_query','order_eligibility'} else {'ticket_id':slots.ticket_id}
            if task.kind=='order_eligibility':args['requested_amount']=slots.requested_amount
            if task.kind=='ticket_list':
                from smart_cs.semantic.resolver import STATUS_CODES
                args={}
                statuses=[code for label,code in STATUS_CODES.items() if label in task.source.text]
                if len(statuses)==1:args['status']=statuses[0]
            assessed,data=await self.tools.assess(identity,ActionPlan(action={'name':task.kind,'arguments':args}),binding=state.get('turn_id'))
            assessed.executed=assessed.status=='read_ready';validation=assessed.model_dump(mode='json')
            if assessed.status!='read_ready':text=format_plan(assessed)
            elif task.kind=='order_query':text='\n\n'.join(format_order(OrderFacts.model_validate(item)) for item in data) or '当前账号没有找到可查询的订单。'
            elif task.kind=='order_eligibility':
                checked=RefundEligibility.model_validate(data);text=format_order(checked.facts,checked)
            elif task.kind=='ticket_list':
                from smart_cs.agents.action_planner import format_ticket_list
                text=format_ticket_list(data)
            elif task.kind=='ticket_events':
                from smart_cs.agents.action_planner import format_ticket_events
                text=format_ticket_events(data)
            else:text='工单号：'+data['ticket_id']+'；状态：'+data['status']+'；版本：'+str(data['version'])+'。'
        refs=scoped_references(state)
        facts=dict(state.get('ticket_evidence') or {})
        if data is not None:
            remember_tool_result(refs,task.kind,data,validation.get('parameters',{}),state)
            visible=data if task.kind!='ticket_query' else {k:data[k] for k in ['ticket_id','status','version','allowed_transitions']}
            facts[task.id]={'tool':task.kind,'result':visible}
        return {**state,'resource_references':refs,'action_plan':validation,'ticket_evidence':facts,'task_result':{'data':data,'reason_code':reason,'validation':validation,'text':text},
            'current_agent':'ticket_handler','agent_steps':append_step(state,'ticket_handler'),
            'agent_models':record_model(state,'ticket_handler',self.ticket_model)}

    async def collect(self,state):
        if not state.get('task_plan'):return {}
        plan=parse_task_plan(state['task_plan']);task=next(t for t in plan.tasks if t.id==plan.active_task_id)
        results=dict(state.get('sub_results',{}));action=state.get('action_plan') or {}
        if task.kind=='policy_lookup':
            evidence=state.get('knowledge_evidence',{});text=results.pop('knowledge_rag','')
            task.result={'text':text,'knowledge_evidence':evidence}
            okay=evidence.get('status')=='answered' and evidence.get('protocol')=='grounded-rag-v1' and bool(evidence.get('citations'))
            if not okay and plan.protocol==PROTOCOL_V2:
                reason = evidence.get('reason_code')
                try:
                    text = policy_notice(reason, task.source.text)
                except (KeyError, TypeError):
                    reason = 'invalid_output'
                    text = policy_notice(reason, task.source.text)
                task.status, task.reason_code = 'blocked', policy_task_reason(reason)
                task.result = {'text':text, 'knowledge_evidence':evidence}
            elif not okay:stop(plan,'POLICY_EVIDENCE_UNAVAILABLE')
            else:task.status='completed'
        else:
            task.result=state.get('task_result') or {};text=task.result.get('text','')
            if not action or action.get('status') in {'rejected','needs_information'}:
                if plan.protocol==PROTOCOL_V2:
                    task.status,task.reason_code='blocked','TASK_VALIDATION_FAILED'
                    text='当前账号无法完成这一项核验，请核对资源编号和申请条件。'
                    results[task.id]=text
                else:stop(plan,'TASK_VALIDATION_FAILED')
            elif task.kind=='order_eligibility' and task.result['data']['decision']!='allowed':
                task.status='completed'
                if plan.protocol==PROTOCOL_V2:task.reason_code='ORDER_NOT_ELIGIBLE'
                else:stop(plan,'ORDER_NOT_ELIGIBLE')
                results['task_notice']='订单核验未满足自动登记条件，请核实申请条件。'
            elif task.kind=='ticket_query':
                task.status='completed'
                if plan.slots.expected_version is None:plan.slots.expected_version=task.result['data']['version']
            elif task.kind in WRITES:task.status='waiting_approval';plan.status='waiting_approval'
            else:task.status='completed'
            if task.kind in WRITES and plan.status=='blocked':results['task_notice']='动作计划未通过检查，未继续办理，请核实信息或重新提出请求。'
        if task.kind not in WRITES:results[task.id]=text
        plan.active_task_id=None
        update={'task_plan':plan.model_dump(),'sub_results':results,'task_result':{},'agent_steps':append_step(state,'task_collect')}
        if plan.protocol==PROTOCOL_V2 and task.status=='blocked' and task.kind!='policy_lookup':
            update['action_plan']={}
        return update

    async def after_review(self,state):
        # A memory-only answer can interrupt a plan that still needs user input.
        if state.get('memory_handled') or not state.get('task_plan'):return {}
        plan=parse_task_plan(state['task_plan'])
        if not state.get('compliance_passed') or (plan.status=='waiting_approval' and not state.get('action_plan')):
            stop(plan,'CONTENT_OR_ACTION_REVIEW_BLOCKED')
        return {'task_plan':plan.model_dump()}


def completed_execution_plan(raw,result):
    if not raw:return {}
    plan=parse_task_plan(raw)
    for task in plan.tasks:
        if task.status=='waiting_approval':task.status='completed';task.result={'action_id':result['action_id'],'ticket_id':result['ticket_id']}
    plan.status='partial' if plan.protocol==PROTOCOL_V2 and any(t.status!='completed' for t in plan.tasks) else 'completed'
    plan.active_task_id=None;plan.missing_fields=[]
    return plan.model_dump()
