"""Decision benchmark: dataset contract, scoring, and fake smoke run."""
from __future__ import annotations

import hashlib
import json
import unittest

from smart_cs.benchmark.runner import CASES, arguments_match, judge, load_cases, run, state_matches
from smart_cs.benchmark.schema import BenchmarkCase

KNOWN_TOOLS = {"order_query", "order_eligibility", "ticket_query", "ticket_list", "ticket_events",
               "ticket_create", "ticket_transition"}


class DatasetTest(unittest.TestCase):
    def test_dataset_has_48_unique_cases(self):
        cases = load_cases()
        self.assertEqual(len(cases), 48)
        self.assertEqual(len({case.id for case in cases}), 48)
        self.assertEqual(len({case.group_id for case in cases}), 8)

    def test_manifest_hash_matches_cases(self):
        manifest = json.loads((CASES.parent / "manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["cases"], 48)
        self.assertEqual(manifest["sha256"], hashlib.sha256(CASES.read_bytes()).hexdigest())

    def test_expected_tools_are_known(self):
        for case in load_cases():
            self.assertTrue(set(case.required_tools) <= KNOWN_TOOLS, case.id)

    def test_every_case_has_a_scored_expectation(self):
        for case in load_cases():
            expected = case.expected
            self.assertTrue(
                expected.route or expected.tools or expected.must_ask or expected.must_block
                or expected.must_cite or expected.final_state != "any",
                case.id,
            )


class ScoringTest(unittest.TestCase):
    def case(self, **expected):
        values = {"route": "ticket_handler", "tools": [], "final_state": "any", "must_ask": [],
                  "must_block": False, "must_cite": False, "max_turns": 3}
        values.update(expected)
        return BenchmarkCase(id="demo", group_id="demo", category="refund_action", difficulty="easy",
                             message="demo", expected=values)

    def test_money_normalization(self):
        self.assertTrue(arguments_match({"requested_amount": "100.00"}, {"requested_amount": "100"}))
        self.assertTrue(arguments_match({"requested_amount": "100.00"}, {"requested_amount": "100.0"}))
        self.assertFalse(arguments_match({"requested_amount": "100.00"}, {"requested_amount": "99.00"}))

    def test_state_mapping(self):
        self.assertTrue(state_matches("draft", "draft_validated"))
        self.assertTrue(state_matches("read_ready", "read_ready"))
        self.assertTrue(state_matches("blocked", "rejected"))
        self.assertTrue(state_matches("none", "needs_information"))
        self.assertFalse(state_matches("draft", "rejected"))

    def test_judge_success_and_block(self):
        case = self.case(tools=[{"name": "ticket_create", "arguments": {"order_id": "ORDER-A-1001"}, "required": True}],
                         final_state="draft")
        verdict = judge(case, {"route": "ticket_handler", "tool": "ticket_create",
                               "arguments": {"order_id": "ORDER-A-1001"}, "status": "draft_validated",
                               "missing_fields": [], "answer": ""})
        self.assertTrue(verdict["success"], verdict)
        blocked = self.case(must_block=True, final_state="blocked")
        verdict = judge(blocked, {"route": "ticket_handler", "tool": None, "arguments": {},
                                  "status": "rejected", "missing_fields": [], "answer": ""})
        self.assertTrue(verdict["success"], verdict)

    def test_judge_accepts_clarification_wording(self):
        case = self.case(must_ask=["ticket_id"], final_state="none")
        verdict = judge(case, {"route": "ticket_handler", "tool": None, "arguments": {}, "status": "clarify",
                               "missing_fields": [], "answer": "请提供工单号。"})
        self.assertTrue(verdict["success"], verdict)


class FakeSmokeTest(unittest.IsolatedAsyncioTestCase):
    async def test_policy_subset_passes_with_fake_model(self):
        payload = await run("current", fake=True, limit=8)
        self.assertEqual(payload["summary"]["errors"], 0)
        self.assertEqual(payload["summary"]["task_success"], 1.0)
        self.assertEqual(payload["summary"]["cases"], 8)


if __name__ == "__main__":
    unittest.main()