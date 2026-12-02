"""Invoke existing authorised capabilities via an independent, versioned interface."""
from collections.abc import Awaitable, Callable

from pydantic import ValidationError

from smart_cs.schemas.actions import ActionPlan, PlanValidation
from smart_cs.schemas.errors import ApplicationError
from smart_cs.schemas.identity import IdentityContext
from smart_cs.services.access import principal_context
from smart_cs.semantic.resolver import normalize_status_field
from smart_cs.semantic.catalog import BUSINESS_OPERATIONS, require_actor
from smart_cs.semantic.contracts import PolicyArguments, PolicyCandidates, SemanticRequest, SemanticResult


class SemanticService:
    def __init__(
        self,
        assess: Callable[..., Awaitable[tuple[PlanValidation, dict | list | None]]] | None = None,
        *,
        search: Callable[..., Awaitable[list[dict]]] | None = None,
        rerank: Callable[..., Awaitable[list[dict]]] | None = None,
    ):
        self._assess = assess
        self._search = search
        self._rerank = rerank

    async def invoke(self, request: SemanticRequest, actor: IdentityContext, *, binding=None) -> SemanticResult | PolicyCandidates:
        require_actor(actor)
        if request.operation == 'policy_lookup':
            try:
                policy = PolicyArguments.model_validate(request.arguments)
            except ValidationError:
                raise ApplicationError('INVALID_TOOL_ARGUMENTS', '知识查询参数不符合语义契约。', 422) from None
            return await self._lookup_policy(policy, actor)
        if request.operation not in BUSINESS_OPERATIONS:
            raise ApplicationError('SEMANTIC_OPERATION_UNSUPPORTED', '此操作须通过对应业务入口处理。', 422)
        arguments = request.arguments
        if request.operation == 'ticket_list':
            arguments = normalize_status_field(arguments, 'status')
        elif request.operation == 'ticket_transition':
            arguments = normalize_status_field(arguments, 'target_status')
        try:
            plan = ActionPlan(action={'name': request.operation, 'arguments': arguments})
        except ValidationError:
            raise ApplicationError('INVALID_TOOL_ARGUMENTS', '工具参数不符合类型化契约。', 422) from None
        return await self.invoke_plan(plan, actor, binding=binding)

    async def invoke_plan(self, plan: ActionPlan, actor: IdentityContext, *, binding=None) -> SemanticResult:
        require_actor(actor)
        if self._assess is None:
            raise ApplicationError('SEMANTIC_CAPABILITY_UNAVAILABLE', '订单或工单服务暂不可用。', 503)
        validation, data = await self._assess(actor, plan, binding=binding)
        return SemanticResult(
            operation=validation.tool, status=validation.status, data=data, validation=validation,
            reason_codes=validation.reason_codes, missing_fields=validation.missing_fields,
            fact_versions=validation.fact_versions, policy_version=validation.policy_version,
        )

    async def _lookup_policy(self, request: PolicyArguments, actor: IdentityContext) -> PolicyCandidates:
        if self._search is None or self._rerank is None:
            raise ApplicationError('SEMANTIC_CAPABILITY_UNAVAILABLE', '知识检索服务暂不可用。', 503)
        token = principal_context.set(actor)
        try:
            candidates = await self._search(request.query, top_k=request.candidate_k)
            documents = await self._rerank(request.query, candidates, top_k=request.context_k)
            return PolicyCandidates(retrieved_count=len(candidates), documents=documents)
        finally:
            principal_context.reset(token)
