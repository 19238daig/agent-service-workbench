"""Typed planning contracts; direct model calls remain read-only.

Protected writes use the separate durable, approved-action execution service.
"""
from smart_cs.semantic.catalog import ARGUMENTS, DESCRIPTIONS, READ_TOOLS


def tool_catalog(*,protected_execution=False):
    return [{'name':name,'description':('仅通过已确认、已审批的动作ID执行此写工具；原始参数不能直接执行' if protected_execution and name not in READ_TOOLS else DESCRIPTIONS[name]),'read_only':name in READ_TOOLS,
        'execution_enabled':name in READ_TOOLS or protected_execution,'input_schema':model.model_json_schema(),
        'execution_mode':'read' if name in READ_TOOLS else 'approved_action_only' if protected_execution else 'draft_only',
        'protocol':'action-plan-v1'} for name,model in ARGUMENTS.items()]
