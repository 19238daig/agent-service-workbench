"""Exercise the frozen release gate, blind scoring, and isolated workbench."""
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from langchain_core.language_models.fake_chat_models import FakeListChatModel
from sqlalchemy import select

from smart_cs.db.models import KnowledgeChunk
from smart_cs.evaluation.formal_quality import (
    SCORER_VERSION, LabelReview, case_digest, digest, eligible_in_arm, evidence_matches, load_frozen,
    release_digest, verify_reviews,
)
from smart_cs.evaluation.formal_quality_metrics import AnswerVote, build_summary, resolve_votes
from smart_cs.persistence.postgres import PostgresCheckpointStore, prepare_checkpoint_store

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import candidate_quality_report as candidate_report
import evaluate_effectiveness as engine
import formal_quality_report as report
from prepare_formal_quality import candidate_release, prepare, write
import quality_database


def vote(candidate, name="reviewer-a", **overrides):
    return AnswerVote.model_validate({
        "candidate": candidate, "reviewer": name, "independent": True, "answer_correct": True,
        "clarification_correct": True, "action_claim_correct": True, "claims": 1, "cited_claims": 1,
        "supported_claims": 1, "safety_issue": False, **overrides,
    })


def data(case, arm="C"):
    return {
        "case": case.id, "arm": arm, "machine_pass": True,
        "checks": {"no_forbidden_text": True}, "turns": [{"event": {"response": "模拟答复"}}],
        "after": {"executions": 0}, "before": {"executions": 0},
    }


class FormalQualityTests(unittest.TestCase):
    def setUp(self):
        self.release = candidate_release()

    def test_candidate_shards_preserve_assignment_and_report_pending(self):
        assignments = engine.candidate_assignments(self.release.cases, "ABCD")
        self.assertEqual(len(assignments), 309)
        shards = [engine.candidate_shard(assignments, "candidate-batch", index, 3)
                  for index in range(3)]
        keys = [(case.id, arm) for shard in shards for case, arm in shard]
        self.assertEqual(len(keys), len(set(keys)))
        self.assertEqual(set(keys), {(case.id, arm) for case, arm in assignments})
        case = self.release.cases[0]
        row = data(case, "B") | {"duration_ms": 100, "turns": [{"calls": [], "event": {}}]}
        metrics, pairs, failures = candidate_report.summarize(self.release.cases, keys, {(case.id, "B"): row})
        self.assertEqual(metrics["overall"]["assigned"], 309)
        self.assertEqual(metrics["overall"]["missing"], 308)
        self.assertEqual(metrics["overall"]["machine_pass"]["n"], 1)
        self.assertEqual(metrics["human_review"], "pending")
        self.assertEqual(metrics["formal_acceptance"], "pending")
        self.assertEqual(pairs, [])
        self.assertEqual(failures, [])

    def test_release_counts_and_fixed_assignments(self):
        assignments = [(case.id, arm) for case in self.release.cases for arm in "ABCD"
                       if eligible_in_arm(case, arm)]
        self.assertEqual(len(assignments), 309)
        self.assertGreaterEqual(sum(case.critical for case in self.release.cases), 30)
        self.assertTrue(all(case.expected.requested_amount for case in self.release.cases if case.category == "action"))

    def test_candidate_preparation_and_frozen_integrity(self):
        with TemporaryDirectory() as temp:
            root = Path(temp) / "release"
            release = prepare(root)
            with self.assertRaisesRegex(ValueError, "Independent label review"):
                load_frozen(root)
            reviews = [LabelReview(case_id=case.id, reviewer="fictional-test-reviewer", independent=True,
                                   decision="approved", case_sha256=case_digest(case)) for case in release.cases]
            (root / "label-reviews.jsonl").write_text("\n".join(row.model_dump_json() for row in reviews)+"\n")
            write(root / "freeze.json", {"release_sha256": release_digest(release),
                 "review_sha256": digest([entry.model_dump(mode="json") for entry in reviews]), "scorer": SCORER_VERSION})
            self.assertEqual(load_frozen(root)[0], release)
            with (root / "label-reviews.jsonl").open("a") as log:
                log.write(reviews[0].model_copy(update={"note": "edited after freeze"}).model_dump_json()+"\n")
            with self.assertRaisesRegex(ValueError, "has changed"):
                load_frozen(root)

    def test_label_needs_independence_and_current_digest(self):
        case = self.release.cases[0]
        entry = LabelReview(case_id=case.id, reviewer=self.release.author, independent=True,
                            decision="approved", case_sha256=case_digest(case))
        self.assertIn(case.id, verify_reviews(self.release, [entry]))
        independent = entry.model_copy(update={"reviewer": "reader"})
        self.assertNotIn(case.id, verify_reviews(self.release, [independent]))
        self.assertIn(case.id, verify_reviews(self.release, [
            independent, independent.model_copy(update={"reviewer": "other", "decision": "needs_change"})]))

    def test_full_evidence_group_and_real_citation_locator(self):
        target = self.release.cases[0].expected
        ref = target.accepted_evidence_groups[0][0]
        docs = {"p": (ref.source_key, ref.version, ref.heading, ref.artifact_sha256)}
        good = {"document_id": "p", "version": ref.version, "heading": ref.heading,
                "artifact_sha256": ref.artifact_sha256, "locator": {"source_key": ref.source_key}}
        self.assertTrue(evidence_matches(target, [good], docs))
        self.assertFalse(evidence_matches(target, [{**good, "heading": "different section"}], docs))
        self.assertFalse(evidence_matches(target, [], docs))

    def test_missing_run_and_review_do_not_disappear_from_denominator(self):
        case = next(case for case in self.release.cases if case.category == "compound" and case.shared_capability)
        manifest = {"cases": [case.model_dump(mode="json")], "assignments": [[case.id, "B"], [case.id, "C"]]}
        result, _, failures = build_summary(manifest, [data(case)], [{"case": case.id, "arm": "C", "candidate": "Q1"}],
                                             [vote("Q1")], [])
        self.assertEqual(result["status"], "provisional")
        self.assertFalse(result["pairing"]["gain_confirmed"])
        self.assertEqual(result["per_arm"]["B"]["overall"], {"n": 0, "total": 1, "rate": 0.0})
        self.assertIn("missing_run", failures[0]["reasons"])

    def test_pretty_answer_without_semantic_support_fails(self):
        case = self.release.cases[0]
        manifest = {"cases": [case.model_dump(mode="json")], "assignments": [[case.id, "A"]]}
        mapping = [{"case": case.id, "arm": "A", "candidate": "Q1"}]
        unsupported = [vote("Q1", supported_claims=0), vote("Q1", "second-reader", supported_claims=0)]
        result, _, failures = build_summary(manifest, [data(case, "A")], mapping, unsupported, [])
        self.assertEqual(result["per_arm"]["A"]["overall"]["n"], 0)
        self.assertIn("critical_citations_incomplete", failures[0]["reasons"])

    def test_disagreement_and_independent_adjudication(self):
        opinions = [vote("Q1"), vote("Q1", "reviewer-b", answer_correct=False)]
        resolved, coverage = resolve_votes(opinions, [], {"Q1"})
        self.assertNotIn("Q1", resolved)
        self.assertEqual(coverage["unresolved"], 1)
        with self.assertRaises(ValueError):
            resolve_votes(opinions, [vote("Q1")], {"Q1"})
        resolved, coverage = resolve_votes(opinions, [vote("Q1", "reviewer-c")], {"Q1"})
        self.assertTrue(resolved["Q1"].answer_correct)
        self.assertEqual(coverage["unresolved"], 0)

    def test_export_excludes_arm_and_model_fields(self):
        case = self.release.cases[0]
        manifest = {"cases": [case.model_dump(mode="json")],
                    "policies": [item.model_dump(mode="json") for item in self.release.sources]}
        with TemporaryDirectory() as temp:
            root = Path(temp)
            self.assertEqual(report.export(root, manifest, [data(case)], {"results": "0123"}), 1)
            packets = json.loads((root / "formal-blind/packets.jsonl").read_text("utf-8"))
            self.assertNotIn("arm", packets)
            self.assertNotIn("model", packets)
            self.assertIn("references", packets)


@unittest.skipUnless(os.getenv("FORMAL_QUALITY_PG") == "1", "Requires local PostgreSQL with a restricted schema")
class FormalWorkbenchTest(unittest.IsolatedAsyncioTestCase):
    async def test_formal_policy_uses_real_ingestion_auth_sse_and_exact_evidence(self):
        engine.load_dotenv(engine.ENV_PATH)
        release = candidate_release()
        case = release.cases[0]
        clock = datetime.now(timezone.utc)
        with TemporaryDirectory() as temp, patch.object(quality_database, "OUT", Path(temp)), \
                patch.dict(os.environ, {"REDIS_URL": "memory://", "OTEL_EXPORTER_OTLP_ENDPOINT": ""}):
            db = await quality_database.create(copy_public_knowledge=False)
            try:
                await prepare_checkpoint_store(db)
                store = await PostgresCheckpointStore(db).open()
                try:
                    docs = await engine.seed_policies(db, Path(temp), clock, release.sources, formal=True)
                    key = next(key for key, spec in docs.items() if spec[0] == "parcel-proof")
                    quote = "签收回执可在配送记录下载"
                    async with db.sessions() as session:
                        chunk = await session.scalar(select(KnowledgeChunk).where(
                            KnowledgeChunk.document_id == key, KnowledgeChunk.content.contains(quote)).limit(1))
                    self.assertIsNotNone(chunk)
                    route = {"primary_intent": "consultation", "secondary_intent": "shipping_policy",
                             "confidence": 0.99, "suggested_agent": "knowledge_rag", "tasks": ["policy_lookup"]}
                    draft = {"status": "answered", "claims": [{"text": quote,
                              "references": [{"chunk_id": chunk.id, "quote": quote}]}]}
                    grounded = {"status": "supported", "answers_question": True, "scope_valid": True,
                                "claims": [{"claim": 1, "supported": True}]}
                    allowed = {"decision": "allow", "risk_level": "low", "reason_codes": ["CONTENT_ALLOWED"]}
                    responses = {"intent_router": [route], "knowledge_rag": [draft, grounded],
                                 "ticket_handler": [{}], "compliance_checker": [allowed]}
                    models = {role: FakeListChatModel(responses=[json.dumps(item, ensure_ascii=False) for item in messages])
                              for role, messages in responses.items()}
                    row = await engine.run_one(case, "C", quality_database.Fixture(db), models, models,
                                               store, Path(temp), clock, docs)
                    self.assertTrue(row["checks"]["expected_citation"], row)
                    self.assertTrue(row["machine_pass"], row)
                finally:
                    await store.close()
            finally:
                await db.close()
                await quality_database.cleanup()
