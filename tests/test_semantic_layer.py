"""Versioned contracts, auth scope and compatibility checks for the semantic layer."""
import json
import unittest
from typing import get_args
from unittest.mock import AsyncMock, patch

import httpx
from langchain_core.language_models.fake_chat_models import FakeListChatModel

from test_approvals import ApprovalFixture
from smart_cs.agents.intent_router import IntentRouterAgent
from smart_cs.schemas.errors import ApplicationError
from smart_cs.schemas.tickets import TicketStatus
from smart_cs.semantic.catalog import describe_operations
from smart_cs.semantic.contracts import ManualArguments, PolicyCandidates, SEMANTIC_VERSION, SemanticRequest
from smart_cs.semantic.resolver import ResolutionContext, required_fields, resolve
from smart_cs.semantic.service import SemanticService
from smart_cs.services.access import principal_context
from smart_cs.services.execution import ActionExecutionService


class SemanticLayerTests(ApprovalFixture, unittest.IsolatedAsyncioTestCase):
    async def test_catalog_scope_and_rollback_via_existing_authenticated_api(self):
        from smart_cs.api.dependencies import current_identity
        from smart_cs.api.main import app

        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://test') as client:
            self.assertEqual((await client.get('/api/semantic/catalog')).status_code, 401)
            with patch.dict(app.dependency_overrides, {current_identity: lambda: self.a}):
                with patch.dict('os.environ', {'SEMANTIC_LAYER_ENABLED': 'true'}):
                    response = await client.get('/api/semantic/catalog')
                    self.assertEqual(response.status_code, 200)
                    self.assertEqual(response.headers['Cache-Control'], 'no-store')
                    result = response.json()
                    self.assertEqual(result['semantic_version'], SEMANTIC_VERSION)
                    self.assertEqual(set(item['code'] for item in result['ticket_statuses']), set(get_args(TicketStatus)))
                    self.assertIn('refund_eligibility', {item['name'] for item in result['concepts']})
                    operations = {item['name']: item for item in result['operations']}
                    self.assertEqual(operations['ticket_create']['mode'], 'draft')
                    self.assertEqual(operations['manual_lookup']['mode'], 'self_service')
                    self.assertEqual(operations['order_eligibility']['input_schema']['required'], ['order_id'])
                with patch.dict('os.environ', {'SEMANTIC_LAYER_ENABLED': 'false'}):
                    response = await client.get('/api/semantic/catalog')
                    self.assertEqual(response.json(), {'enabled': False, 'semantic_version': SEMANTIC_VERSION,
                                                       'concepts': [], 'operations': [], 'ticket_statuses': []})

    async def test_semantic_read_matches_legacy_and_never_exposes_foreign_order(self):
        args = {'order_id': self.order}
        query = SemanticRequest(operation='order_eligibility', arguments=args)
        result = await self.service.semantic.invoke(query, self.a)
        with patch.dict('os.environ', {'SEMANTIC_LAYER_ENABLED': 'false'}):
            legacy = await self.service.call_read(self.a, query.operation, args)
        self.assertEqual(result.data, legacy)
        self.assertEqual(result.status, 'read_ready')
        self.assertEqual(legacy['maximum_refund_amount'], '350.00')
        self.assertEqual(result.fact_versions, {f'order:{self.order}': 3})
        self.assertEqual(result.policy_version, legacy['policy_version'])
        ticket_rows = await self.service.semantic.invoke(SemanticRequest(operation='ticket_list',
                                                                         arguments={'status': '处理中'}), self.a)
        self.assertEqual([row['ticket_id'] for row in ticket_rows.data['tickets']], [self.ticket])

        denied = await self.service.semantic.invoke(query, self.b)
        self.assertEqual(denied.status, 'rejected')
        self.assertIn('ORDER_NOT_FOUND', denied.reason_codes)
        self.assertIsNone(denied.data)
        forged = SemanticRequest(operation=query.operation, arguments={**args, 'user_id': self.a.subject_id})
        with self.assertRaisesRegex(ApplicationError, 'INVALID_TOOL_ARGUMENTS'):
            await self.service.semantic.invoke(forged, self.b)

    async def test_semantic_draft_does_not_change_hash_or_approval_and_rollback_keeps_receipt(self):
        before = await self.facts()
        plan = self.plan()
        with patch.dict('os.environ', {'SEMANTIC_LAYER_ENABLED': 'false'}):
            legacy = await self.service.validate(self.a, plan, binding='same-turn')
        with patch.dict('os.environ', {'SEMANTIC_LAYER_ENABLED': 'true'}):
            draft = await self.service.semantic.invoke_plan(plan, self.a, binding='same-turn')
            self.assertEqual(draft.status, 'draft_validated')
            self.assertEqual(draft.validation, legacy)
            self.assertFalse(draft.validation.execution_enabled)
            self.assertEqual(await self.facts(), before)
            approved = await self.approvals.create(self.a, await self.draft())
            await self.approvals.decide(self.a, approved['action_id'], self.decision(approved))
        executions = ActionExecutionService(self.db, clock=lambda: self.now)
        with patch.dict('os.environ', {'SEMANTIC_LAYER_ENABLED': 'false'}):
            receipt = await executions.execute(self.a, approved['action_id'], approved['parameter_hash'])
        with patch.dict('os.environ', {'SEMANTIC_LAYER_ENABLED': 'true'}):
            self.assertEqual(await executions.execute(self.a, approved['action_id'], approved['parameter_hash']), receipt)
        self.assertFalse(receipt['funds_refunded'])

    async def test_policy_capability_sets_principal_for_both_adapters_and_restores_it(self):
        async def search(query, top_k):
            self.assertEqual(principal_context.get(), self.a)
            self.assertEqual((query, top_k), ('说明书', 5))
            return [{'id': 'allowed-chunk', 'version': 'v1'}]

        async def rerank(query, documents, top_k):
            self.assertEqual(principal_context.get(), self.a)
            self.assertEqual(top_k, 2)
            return documents

        service = SemanticService(search=search, rerank=rerank)
        args = SemanticRequest(operation='policy_lookup', arguments={'query': '说明书', 'candidate_k': 5, 'context_k': 2})
        outer = principal_context.set(self.b)
        try:
            out = await service.invoke(args, self.a)
            self.assertIsInstance(out, PolicyCandidates)
            self.assertEqual(out.retrieved_count, 1)
            self.assertEqual(out.documents[0]['version'], 'v1')
            self.assertEqual(principal_context.get(), self.b)
        finally:
            principal_context.reset(outer)
        from smart_cs.schemas.identity import IdentityContext
        with self.assertRaisesRegex(ApplicationError, 'UNAUTHENTICATED'):
            await service.invoke(args, IdentityContext(subject_id='anonymous'))
        self.assertEqual(ManualArguments(model_number='DEMO-X1').source_key, 'manual:demo-x1')

    async def test_resolves_alias_and_missing_slots_without_accepting_fabricated_facts(self):
        proposal = resolve(
            {'tasks': ['ticket_transition'], 'slots': {'ticket_id': self.ticket, 'target_status': '已关闭',
                                                     'expected_version': 5, 'reason': '问题已解决'}},
            ResolutionContext(question=f'工单 {self.ticket} 已解决，请改为已关闭。'),
        )
        self.assertEqual(proposal.slots.target_status, 'closed')
        self.assertEqual(required_fields('ticket_transition', proposal.slots), ['expected_version'])
        more = resolve(
            {'tasks': ['ticket_create'], 'slots': {'type': 'refund', 'order_id': self.order, 'requested_amount': '20.00'}},
            ResolutionContext(question='我要申请退款'),
        )
        self.assertIsNone(more.slots.order_id)
        self.assertIsNone(more.slots.requested_amount)
        self.assertIn('requested_amount', required_fields('ticket_create', more.slots))
        self.assertEqual(describe_operations(self.a).semantic_version, SEMANTIC_VERSION)

    async def test_router_clarifies_ambiguous_write_and_drops_write_on_policy_only_request(self):
        proposed = {'primary_intent': 'transaction', 'secondary_intent': 'ticket_create',
                    'suggested_agent': 'ticket_handler', 'confidence': 0.95,
                    'tasks': ['ticket_create'], 'slots': {'type': 'refund'}}
        router = IntentRouterAgent(FakeListChatModel(responses=[json.dumps(proposed)]))
        with patch.dict('os.environ', {'SEMANTIC_LAYER_ENABLED': 'true'}):
            unclear = await router.classify('帮我退单')
            self.assertEqual(unclear.tasks, [])
            self.assertIsNotNone(unclear.clarification)
            lookup = await router.classify('请解释退货政策，只做政策咨询。')
            self.assertEqual(lookup.tasks, ['policy_lookup'])
            self.assertEqual(lookup.suggested_agent, 'knowledge_rag')
