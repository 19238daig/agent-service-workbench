"""Canonical business names and contracts exposed to each existing entry point."""
import os
from dataclasses import dataclass
from typing import Literal

from pydantic import BaseModel

from smart_cs.schemas.actions import (
    OrderArguments, EligibilityArguments, TicketArguments, TicketListArguments,
    TicketEventsArguments, CreateArguments, TransitionArguments,
)
from smart_cs.schemas.errors import ApplicationError
from smart_cs.schemas.identity import IdentityContext
from smart_cs.semantic.contracts import (
    ConceptDescription, ManualArguments, OperationDescription, PolicyArguments, SemanticCatalog, TicketStatusDefinition,
)


@dataclass(frozen=True)
class Operation:
    label: str
    description: str
    arguments: type[BaseModel]
    mode: Literal['read', 'draft', 'self_service'] = 'read'
    required_slots: tuple[str, ...] = ()


BUSINESS_OPERATIONS = {
    'order_query': Operation('核对订单', '只读查询本人订单；省略订单号时分页列出本人订单',
                             OrderArguments, required_slots=('order_id',)),
    'order_eligibility': Operation('核验申请条件', '只读核验本人订单申请条件和金额上限，不创建工单、不退款',
                                   EligibilityArguments, required_slots=('order_id',)),
    'ticket_query': Operation('查询工单', '只读查询本人或已分派给当前客服的工单',
                              TicketArguments, required_slots=('ticket_id',)),
    'ticket_list': Operation('列出工单', '分页列出有权访问的工单，可按单一状态或 status_group=active 查询在办工单。assigned 队列限客服/管理员。', TicketListArguments),
    'ticket_events': Operation('查看工单记录', '只读查询有权访问工单的事件记录', TicketEventsArguments,
                               required_slots=('ticket_id',)),
    'ticket_create': Operation('登记服务工单', '仅提出登记草稿；退款需本人订单和明确申请金额；执行由服务端确认与审批流程处理',
                               CreateArguments, 'draft', ('type', 'summary', 'details')),
    'ticket_transition': Operation('变更工单状态', '仅提出流转草稿；检查工单版本及允许转换；执行由服务端确认与审批流程处理',
                                   TransitionArguments, 'draft', ('ticket_id', 'target_status', 'expected_version', 'reason')),
}
OPERATIONS = {
    **BUSINESS_OPERATIONS,
    'policy_lookup': Operation('查找政策证据', '在当前身份可访问的有效资料中检索依据', PolicyArguments),
    'manual_lookup': Operation('查找商品说明书', '在售后自助入口按完整型号匹配当前公开版本',
                               ManualArguments, 'self_service', ('model_number',)),
}
TICKET_STATUS_LABELS = {
    'created': '待处理', 'processing': '处理中', 'pending_review': '待复核',
    'escalated': '已升级', 'resolved': '已解决', 'closed': '已关闭',
}
SLOT_LABELS = {
    'order_id': '本人订单号', 'ticket_id': '工单号', 'requested_amount': '本次申请金额（元）',
    'type': '申请类型（退款、投诉或通用服务）', 'summary': '申请摘要', 'details': '具体原因或说明',
    'target_status': '希望变更的状态', 'expected_version': '工单当前版本', 'reason': '变更原因',
}

CONCEPTS = (
    ('order', '订单', '订单业务服务', 'OrderFacts'),
    ('ticket', '服务工单', '工单业务服务', 'TicketView'),
    ('policy_evidence', '政策证据', '已发布且有访问权限的有效资料及引用', 'GroundedClaim'),
    ('manual', '商品说明书', '按商品型号匹配的当前公开资料', 'ManualArguments'),
    ('refund_eligibility', '退款申请资格', '订单事实与退款资格规则', 'RefundEligibility'),
    ('action_draft', '办理草稿', '受保护动作校验服务', 'PlanValidation'),
    ('execution_receipt', '执行回执', '已提交的业务事务', 'ExecutionResult'),
)
HANDOFF_DESCRIPTIONS = {
    'manual': ('商品说明书咨询', '核对商品准确型号及可提供的说明书版本'),
    'damage': ('商品破损待核实', '核对订单、商品外观和收货情况'),
    'compensation': ('赔偿诉求待核实', '核对订单、用户诉求及可适用的售后规则'),
    'other': ('售后问题待核实', '核对诉求及处理所需材料'),
}

# Action-plan compatibility exports continue to use the same order and shapes.
ARGUMENTS = {name: op.arguments for name, op in BUSINESS_OPERATIONS.items()}
READ_TOOLS = frozenset(name for name, op in BUSINESS_OPERATIONS.items() if op.mode == 'read')
DESCRIPTIONS = {name: op.description for name, op in BUSINESS_OPERATIONS.items()}


def enabled() -> bool:
    return os.getenv('SEMANTIC_LAYER_ENABLED', 'true').strip().lower() == 'true'


def require_actor(actor: IdentityContext | None) -> None:
    if actor is None or not actor.authenticated:
        raise ApplicationError('UNAUTHENTICATED', '工具调用需要有效登录。', 401)


def describe_operations(actor: IdentityContext) -> SemanticCatalog:
    require_actor(actor)
    if not enabled():
        return SemanticCatalog(enabled=False)
    return SemanticCatalog(
        enabled=True,
        concepts=[ConceptDescription(name=name, label=label, source=source, schema_name=schema_name)
                  for name, label, source, schema_name in CONCEPTS],
        operations=[
            OperationDescription(name=name, label=op.label, description=op.description,
                                 mode=op.mode, input_schema=op.arguments.model_json_schema())
            for name, op in OPERATIONS.items()
        ],
        ticket_statuses=[TicketStatusDefinition(code=code, label=label) for code, label in TICKET_STATUS_LABELS.items()],
    )
