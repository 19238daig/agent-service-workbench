"""Resolve bounded intent proposals and bind slots to user-provided context."""
import re
from collections.abc import Iterable
from decimal import Decimal

from pydantic import BaseModel, ConfigDict, Field

from smart_cs.schemas.tasks import Slots, TaskProposal
from smart_cs.semantic.catalog import BUSINESS_OPERATIONS, TICKET_STATUS_LABELS, OPERATIONS
from smart_cs.semantic.contracts import ResolvedProposal

STATUS_CODES = {label: code for code, label in TICKET_STATUS_LABELS.items()}


class ResolutionContext(BaseModel):
    model_config = ConfigDict(extra='forbid')
    question: str
    replies: list[str] = Field(default_factory=list)
    previous_slots: Slots | None = None


def normalize_status_field(raw, field: str):
    if not isinstance(raw, dict):
        return raw
    status = raw.get(field)
    if isinstance(status, str) and status.strip() in STATUS_CODES:
        return {**raw, field: STATUS_CODES[status.strip()]}
    return raw


def has_literal(value: str, text: str) -> bool:
    return bool(re.search(r'(?<![A-Za-z0-9_-])' + re.escape(value) + r'(?![A-Za-z0-9_-])', text))


def amounts_in(texts: Iterable[str]) -> set[Decimal]:
    amounts = set()
    for text in texts:
        for pattern in (
            r'(?<![A-Za-z0-9_-])(\d+(?:\.\d{1,2})?)\s*(?:元|块|人民币)',
            r'(?:金额|退款|退|￥|¥)\s*(\d+(?:\.\d{1,2})?)(?![\d.])',
        ):
            amounts.update(Decimal(value) for value in re.findall(pattern, text))
    return amounts


def is_explicitly_read_only(question: str) -> bool:
    return bool(re.search(
        r'(?:只|仅)(?:(?:做|想|需要|要)?\s*(?:政策咨询|咨询|查询|查|核验|了解|问|解释|说明)|读)'
        r'|(?:不要|不需要|不想|无需|不再).{0,8}(?:创建|申请|登记|修改)',
        question,
    ))


def ambiguous_intent(question: str) -> str | None:
    if re.search(r'退单|撤单', question) and not re.search(
        r'退款|退货|取消(?:这笔|这张|这)?订单|查(?:看|询)?|规则|政策|只问|不(?:要|想|用)', question
    ):
        from smart_cs.replies import AMBIGUOUS_REFUND
        return AMBIGUOUS_REFUND
    return None


def bind_slots(proposed: Slots, context: ResolutionContext) -> Slots:
    slots = context.previous_slots.model_copy(deep=True) if context.previous_slots else Slots()
    texts = [context.question, *context.replies]
    combined = '\n'.join(texts)
    amounts = amounts_in(texts)
    for key, value in proposed.model_dump(exclude_none=True).items():
        if key in {'order_id', 'ticket_id'} and not has_literal(value, combined):
            continue
        if key == 'requested_amount' and Decimal(value) not in amounts:
            continue
        if key == 'expected_version' and not re.search(r'(?:版本|version)[^\d]{0,15}' + str(value) + r'(?!\d)', combined, re.I):
            continue
        setattr(slots, key, value)
    if slots.type is None:
        if re.search(r'退款|退货', context.question):
            slots.type = 'refund'
        elif '投诉' in context.question:
            slots.type = 'complaint'
    if slots.priority is None:
        slots.priority = 'medium'
    if slots.details and not slots.summary:
        slots.summary = '退款申请' if slots.type == 'refund' else '服务申请'
    return slots


def resolve(proposal: dict, context: ResolutionContext | None = None) -> ResolvedProposal:
    if set(proposal) - {'tasks', 'slots'}:
        raise ValueError('Unexpected task proposal fields')
    raw_tasks = proposal.get('tasks')
    raw_slots = normalize_status_field(proposal.get('slots', {}), 'target_status')
    if raw_tasks is None or raw_tasks == []:
        tasks, slots = [], Slots.model_validate(raw_slots)
    else:
        parsed = TaskProposal.model_validate({'tasks': raw_tasks, 'slots': raw_slots})
        tasks, slots = parsed.tasks, parsed.slots
        if len(set(tasks)) != len(tasks):
            raise ValueError('Duplicate tasks')
    if context is None:
        return ResolvedProposal(tasks=tasks, slots=slots)
    clarification = ambiguous_intent(context.replies[-1] if context.replies else context.question)
    if clarification:
        return ResolvedProposal(clarification=clarification)
    if is_explicitly_read_only(context.question) and not context.previous_slots:
        tasks = [task for task in tasks if task not in BUSINESS_OPERATIONS or BUSINESS_OPERATIONS[task].mode != 'draft']
    return ResolvedProposal(tasks=tasks, slots=bind_slots(slots, context))


def required_fields(operation: str, slots: Slots) -> list[str]:
    keys = OPERATIONS[operation].required_slots
    if operation == 'ticket_create' and slots.type == 'refund':
        keys += ('order_id', 'requested_amount')
    return [key for key in keys if getattr(slots, key) is None]
