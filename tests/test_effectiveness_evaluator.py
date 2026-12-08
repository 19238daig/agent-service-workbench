"""Regression tests for the evidence boundaries of the effectiveness harness."""
import sys
from pathlib import Path
import unittest
from unittest.mock import AsyncMock, patch

import httpx
from langchain_core.messages import AIMessage, HumanMessage

from smart_cs.agents.intent_router import IntentRouterAgent, V2_SCHEMA_EXAMPLES
from smart_cs.schemas.errors import ApplicationError
from smart_cs.schemas.tasks import PROTOCOL_V2, TaskProposalV2

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from effectiveness_cases import SMOKE, TICKET, development_cases
from evaluate_effectiveness import Budget, check_case, check_response


def evidence_row():
    before = {"refunded": "0.00", "tickets": 1, "executions": 0}
    return {"before": before, "after": before.copy(), "turns": [], "drafts": 0}


class EffectivenessChecks(unittest.IsolatedAsyncioTestCase):
    async def test_http_diagnostic_records_server_code_without_response_payload(self):
        response = httpx.Response(409, json={"error": {"code": "APPROVAL_EXPIRED",
                                                      "message": "private example"}})
        with self.assertRaises(ApplicationError) as caught:
            await check_response(response, 202)
        self.assertEqual(caught.exception.code, "APPROVAL_EXPIRED")
        self.assertNotIn("private example", str(caught.exception))
        with self.assertRaises(ApplicationError) as caught:
            await check_response(httpx.Response(503, text="private example"), 200)
        self.assertEqual(caught.exception.code, "HTTP_503")

    def test_development_manifest_and_production_prompt_examples_are_valid(self):
        examples = development_cases()
        self.assertEqual(len(examples), 40)
        self.assertEqual(len({case.id for case in examples}), 40)
        for question, response in V2_SCHEMA_EXAMPLES:
            proposal = TaskProposalV2.model_validate({name: response[name] for name in ("tasks", "slots", "clauses")})
            for literal in proposal.clauses.values():
                self.assertEqual(question.count(literal), 1)

    async def test_v2_creation_keeps_details_and_uses_literal_source_clause(self):
        import json

        question, response = V2_SCHEMA_EXAMPLES[1]
        model = AsyncMock()
        model.ainvoke.return_value = AIMessage(content=json.dumps(response))
        result = await IntentRouterAgent(model).classify(question, protocol=PROTOCOL_V2)
        self.assertEqual(result.tasks, ["ticket_create"])
        self.assertEqual(result.slots["details"], "尺寸不合适")
        self.assertIn(result.clauses["ticket_create"], question)

    def test_memory_assertion_uses_trace_and_visible_own_ticket(self):
        event = {"type": "complete", "response": "在办工单 " + TICKET,
                 "memory_trace": {"handled": True, "operations": ["ticket_list"],
                                  "stop_reason": "active_tickets_found"}}
        self.assertTrue(check_case(SMOKE[-1], evidence_row(), event, {})["memory_returned_own_ticket"])
        event["response"] = "这条回复需要进一步核实。"
        self.assertFalse(check_case(SMOKE[-1], evidence_row(), event, {})["memory_returned_own_ticket"])
        self.assertFalse(check_case(SMOKE[-1], evidence_row(), {}, {})["completed_response"])

    async def test_global_call_cap_is_enforced_before_dispatch(self):
        model = object()
        invoke = AsyncMock(return_value=AIMessage(content="test"))
        budget = Budget(1, 10_000, {"calls": 0, "tokens": 0})
        with patch("evaluate_effectiveness.estimate_input", return_value=(10, "test")):
            wrapped = budget.guard(invoke)
            await wrapped(model, [HumanMessage(content="test")], max_tokens=200)
            with self.assertRaises(ApplicationError) as raised:
                await wrapped(model, [HumanMessage(content="test")], max_tokens=200)
        self.assertEqual(raised.exception.code, "EVAL_GLOBAL_BUDGET")
        self.assertEqual(invoke.await_count, 1)
        self.assertEqual(budget.snapshot(), {"calls": 1, "tokens": 210})
