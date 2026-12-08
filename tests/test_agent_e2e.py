"""End-to-end benchmark: dataset contract, scoring, and fake RAG smoke."""
from __future__ import annotations

import hashlib
import json
import unittest

from smart_cs.benchmark.e2e_runner import CASES, load_cases, plan_matches, run
from smart_cs.benchmark.e2e_schema import E2ECase, RagExpected, WorkflowExpected


class DatasetTest(unittest.TestCase):
    def test_dataset_has_14_cases(self):
        cases = load_cases()
        self.assertEqual(len(cases), 14)
        self.assertEqual(sum(case.kind == "workflow" for case in cases), 8)
        self.assertEqual(sum(case.kind == "rag" for case in cases), 6)
        self.assertEqual(len({case.id for case in cases}), 14)

    def test_manifest_hash_matches(self):
        manifest = json.loads((CASES.parent / "manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["cases"], 14)
        self.assertEqual(manifest["sha256"], hashlib.sha256(CASES.read_bytes()).hexdigest())

    def test_expected_types_match_kind(self):
        for case in load_cases():
            if case.kind == "workflow":
                self.assertIsInstance(case.expected, WorkflowExpected)
            else:
                self.assertIsInstance(case.expected, RagExpected)


class ScoringTest(unittest.TestCase):
    def test_plan_matching(self):
        self.assertTrue(plan_matches("any", None))
        self.assertTrue(plan_matches("none", None))
        self.assertTrue(plan_matches("none", "needs_information"))
        self.assertTrue(plan_matches("draft_validated", "draft_validated"))
        self.assertFalse(plan_matches("draft_validated", "read_ready"))

    def test_case_round_trip(self):
        case = E2ECase(id="demo", kind="rag", category="answerable", message="问题",
                       expected=RagExpected(answer_status="answered", min_citations=1))
        self.assertEqual(E2ECase.model_validate(case.model_dump()).rag_expected.min_citations, 1)


class FakeSmokeTest(unittest.IsolatedAsyncioTestCase):
    async def test_fake_rag_subset_passes(self):
        payload = await run(fake=True)
        self.assertEqual(payload["summary"]["cases"], 6)
        self.assertEqual(payload["summary"]["rag_success"], 1.0)
        self.assertEqual(payload["summary"]["unsupported_release"], 0)


if __name__ == "__main__":
    unittest.main()