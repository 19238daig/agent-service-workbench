"""Bind finite tasks to the current human turn and derive their dependencies."""
import re

from smart_cs.schemas.tasks import TaskSource, TaskV2


# Split on explicit joins; ordinary commas often introduce a qualification.
CLAUSE_BREAK = re.compile(
    r'[；;。！？!?;\n]+|[，,]?\s*(?=同时|另外|并且|然后|接着|再(?:查|核|帮|请|申|登)|如果|若|符合条件)'
    r'|[，,]\s*(?=(?:也|并)?(?:查(?:询|一下|看)|列出|核验|核对|解释|说明|帮我|为我))'
)
HINTS = {
    'policy_lookup': r'政策|规则|规定|时效|多久|到账|运费|条件|条款|提醒',
    'order_query': r'订单|实付|支付时间|签收时间',
    'order_eligibility': r'核验|资格|是否符合|可申请|能否|符合条件',
    'ticket_query': r'工单|详情|进度',
    'ticket_list': r'列出|列表|哪些工单|所有工单|我的工单',
    'ticket_events': r'事件|变更记录|处理记录|操作记录|流转记录|历史',
    'ticket_create': r'申请|提交|创建|新建|登记|建单',
    'ticket_transition': r'关闭|变更|流转|修改|改为',
}
ORDER = ('policy_lookup','order_query','order_eligibility','ticket_list','ticket_query','ticket_events','ticket_create','ticket_transition')
WRITES = {'ticket_create', 'ticket_transition'}
REFERENCE = re.compile(r'刚才|其中|那张|该工单|这张')
CONDITIONAL = re.compile(r'如果|依据(?:这|上述)|根据(?:这|上述)|取决于|前提|若|符合.{0,4}才|才(?:查|核|登|申|办|创|关)')
TICKET_ID = re.compile(r'(?<![A-Za-z0-9_-])TK-[A-Za-z0-9_-]+(?![A-Za-z0-9_-])', re.I)


def _spans(goal):
    start = 0
    for match in CLAUSE_BREAK.finditer(goal):
        if match.start() > start:
            yield start, match.start()
        start = match.end()
    if start < len(goal):
        yield start, len(goal)


def _include_condition(goal, spans, start):
    """Keep a leading conditional attached even when separated by a comma or '再'."""
    for a,b in reversed(spans):
        if a>=start:
            continue
        if re.search(r'[；;。！？!?\n]',goal[b:start]) or not CONDITIONAL.search(goal[a:b]):
            break
        if re.search(r'帮我|为我|替我|查询|列出|登记|创建|提交|关闭',goal[a:b]):
            break
        start=a
    return start


def _source(kind, goal, message_id, quote, single):
    spans = [(a,b) for a,b in _spans(goal) if goal[a:b].strip(' ，,')]
    if quote is not None:
        # Exact and unique. Expand to the full clause so a model cannot omit a negation.
        if not quote.strip() or goal.count(quote) != 1:
            return None
        start = goal.index(quote)
        end = start + len(quote)
        selected = [(a,b) for a,b in spans if a < end and b > start]
        if not selected:
            return None
        a,b = selected[0][0],selected[-1][1]
    elif single or len(spans) == 1:
        a,b = 0,len(goal)
    else:
        candidates = [(a,b) for a,b in spans if re.search(HINTS[kind],goal[a:b])]
        if kind == 'policy_lookup':
            specific = [(a,b) for a,b in candidates if re.search(r'政策|规则|时效|多久|到账|运费',goal[a:b])
                        and not CONDITIONAL.search(goal[a:b])]
            candidates = specific or candidates
        if kind == 'order_eligibility':
            specific = [(a,b) for a,b in candidates if re.search(r'核验|资格|能否|可申请',goal[a:b])]
            candidates = specific or candidates
        if len(candidates) != 1:
            return None
        a,b = candidates[0]
    a=_include_condition(goal,spans,a)
    return TaskSource(message_id=message_id,start=a,end=b,text=goal[a:b])


def compile_tasks(kinds, slots, goal, message_id, clauses):
    """Return server-ordered tasks and a stable reason when no safe plan exists."""
    requested = list(kinds)
    mandatory = {}
    if 'ticket_create' in kinds and slots.type == 'refund':
        mandatory['ticket_create'] = 'order_eligibility'
    if 'ticket_transition' in kinds:
        mandatory['ticket_transition'] = 'ticket_query'
    kinds = sorted(set(kinds) | set(mandatory.values()), key=ORDER.index)
    whole = TaskSource(message_id=message_id,start=0,end=len(goal),text=goal)
    reason = 'TASK_SCOPE_TOO_LARGE' if len(kinds)>6 or len(WRITES.intersection(kinds))>1 else ''
    sources = {}
    for kind in requested:
        source = _source(kind,goal,message_id,clauses.get(kind),len(requested)==1)
        if source is None:
            reason = reason or 'TASK_SOURCE_AMBIGUOUS'
        sources[kind] = source or whole
    for dependent, prerequisite in mandatory.items():
        sources.setdefault(prerequisite,sources[dependent])
    tasks = [TaskV2(id=f't{i}',kind=k,source=sources[k]) for i,k in enumerate(kinds[:6],1)]
    by_kind = {t.kind:t for t in tasks}
    for task in tasks:
        required = []
        if task.kind in mandatory and mandatory[task.kind] in by_kind:
            required.append(by_kind[mandatory[task.kind]])
        if task.kind in {'ticket_query','ticket_events'} and 'ticket_list' in by_kind and REFERENCE.search(task.source.text):
            required.append(by_kind['ticket_list'])
        if task.kind != 'policy_lookup' and 'policy_lookup' in by_kind and CONDITIONAL.search(task.source.text):
            # A policy-conditioned read or write must wait for current evidence.
            if re.search(r'政策|规定|规则|条款|上述|根据这|依据这',task.source.text) or (
                task.kind in WRITES and not re.search(r'订单.{0,8}(?:符合|资格|允许)',task.source.text)):
                required.append(by_kind['policy_lookup'])
        if task.kind in WRITES and 'order_eligibility' in by_kind and CONDITIONAL.search(task.source.text):
            required.append(by_kind['order_eligibility'])
        task.depends_on = list(dict.fromkeys(t.id for t in required))
    return tasks,reason
