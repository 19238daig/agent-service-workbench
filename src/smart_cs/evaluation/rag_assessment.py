"""Evidence anchored to original material so different chunk sets can be compared."""
import math
import re
from pathlib import Path
from statistics import mean
from typing import Literal
import unicodedata

from pydantic import Field, model_validator

from smart_cs.evaluation.assessment import counts
from smart_cs.evaluation.formal_quality import Contract, LabelReview, digest, read_jsonl, verify_reviews
from smart_cs.evaluation.formal_quality_metrics import paired, resolve_votes


class Anchor(Contract):
    source: str
    article: str
    span: str = Field(min_length=3)


class EvidenceGroup(Contract):
    key: str
    anchors: tuple[Anchor, ...] = Field(min_length=1)
    grade: int | None = Field(default=None, ge=1, le=3)


class RagCase(Contract):
    id: str = Field(pattern=r"^[a-z0-9-]+$")
    family: str
    question: str = Field(min_length=5)
    answerability: Literal["answerable", "insufficient"]
    required_facts: tuple[str, ...] = ()
    evidence_groups: tuple[EvidenceGroup, ...] = ()
    accepted_behavior: str

    @model_validator(mode="after")
    def check_case(self):
        keys = {group.key for group in self.evidence_groups}
        if len(keys) != len(self.evidence_groups):
            raise ValueError("Duplicate evidence group")
        if (self.answerability == "answerable") != bool(keys):
            raise ValueError("Evidence groups are required exactly for answerable cases")
        if keys and not self.required_facts:
            raise ValueError("Answerable cases need reference facts")
        if any(group.grade is not None for group in self.evidence_groups) and any(
                group.grade is None for group in self.evidence_groups):
            raise ValueError("Graded ranking requires grades for every required evidence group")
        return self


class RagRelease(Contract):
    author: str = "local-development"
    cases: tuple[RagCase, ...] = Field(min_length=1)
    source_hashes: dict[str, str]


def rag_freeze_state(folder, release):
    votes = [LabelReview.model_validate(item) for item in read_jsonl(folder / "label-reviews.jsonl")]
    pending = verify_reviews(release, votes)
    return pending, {"release_sha256": digest(release.model_dump(mode="json")),
                     "review_sha256": digest([item.model_dump(mode="json") for item in votes]),
                     "scorer": "rag-original-evidence-v1"}


def normalize(text):
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", text)).casefold()


def hit_groups(case, row):
    meta = row.get("metadata", row)
    key = Path(row["source"]).stem, meta.get("heading", "").split(" / ")[-1]
    text = normalize(row["content"])
    return {group.key for group in case.evidence_groups if any(
        (ref.source, ref.article) == key and normalize(ref.span) in text for ref in group.anchors)}


def score_ranking(case, documents, k, *, grades=None):
    selected = documents[:k]
    identifiers = [item["id"] for item in selected]
    record = {"k": k, "depth": len(selected), "ranked_ids": identifiers,
              "context_chars": sum(len(item["content"]) for item in selected)}
    if case.answerability == "insufficient":
        return {**record, "applicable": False}
    groups = [hit_groups(case, row) for row in selected]
    covered = set().union(*groups)
    positions = [idx for idx, hit in enumerate(groups, 1) if hit]
    required = len(case.evidence_groups)
    if grades is None:
        grades = {group.key: group.grade for group in case.evidence_groups if group.grade is not None}
    return {**record, "applicable": True, "matched": sorted(covered), "required": required,
            "complete": len(covered) == required, "recall": len(covered)/required,
            "mrr": 1/positions[0] if positions else 0.0,
            "precision": len(positions)/k if k else None,
            "ndcg": graded_ndcg(groups, grades, k) if grades else None}


def graded_ndcg(ranked_groups, grades, k):
    """Each evidence group contributes once, with its reviewed gain."""
    observed = set()
    value = 0.0
    for rank, group in enumerate(ranked_groups[:k], 1):
        fresh = group - observed
        value += sum(2 ** grades[key] - 1 for key in fresh) / math.log2(rank + 1)
        observed.update(group)
    # A result can cover several groups. A common ideal bundles all evidence in rank 1.
    ideal = sum(2 ** grade - 1 for grade in grades.values())
    return value/ideal if ideal else None


def preflight_rag(cases, historic, corpus_articles):
    case_ids, questions = set(), set()
    old_articles = {(item["source"], item["article"]) for item in historic}
    old_questions = {normalize(item["question"]) for item in historic}
    splits = {}
    for case in cases:
        question = normalize(case.question)
        if case.id in case_ids or question in questions or question in old_questions:
            raise ValueError(f"Duplicate RAG question or ID: {case.id}")
        case_ids.add(case.id)
        questions.add(question)
        for group in case.evidence_groups:
            for ref in group.anchors:
                key = ref.source, ref.article
                if key in old_articles:
                    raise ValueError(f"Overlapping development article: {case.id}")
                if normalize(ref.span) not in corpus_articles.get(key, ""):
                    raise ValueError(f"Unresolved evidence anchor: {case.id}/{group.key}")
                if splits.setdefault(key, case.family) != case.family:
                    raise ValueError(f"Article assigned to conflicting families: {case.id}")
    return {"cases": len(cases), "families": len({item.family for item in cases}),
            "answerable": sum(c.answerability == "answerable" for c in cases), "anchors_verified":
            sum(len(g.anchors) for c in cases for g in c.evidence_groups), "development_overlap": 0}


def retrieval_summary(cases, rows_by_id, stage):
    eligible = [item for item in cases if item.answerability == "answerable"]
    scores = [(rows_by_id.get(item.id) or {}).get(stage) for item in eligible]
    available = [score for score in scores if score and score.get("applicable")]
    metrics = {}
    for key in ("recall", "mrr", "precision", "ndcg", "context_chars"):
        values = [row[key] for row in available if row.get(key) is not None]
        metrics[key] = {"value": mean(values) if values else None, "scored": len(values)}
    return {"assigned": len(eligible), "scored": len(available), "metrics": metrics,
            "complete": counts([value.get("complete") if value else None for value in scores])}


def rag_results(cases, rows, assignments, mapping, votes, adjudications):
    by_key = {(row["case"], row["arm"]): row for row in rows}
    review_ids = {(item["case"], item["arm"]): item["candidate"] for item in mapping}
    wanted = {key for key, row in by_key.items() if row.get("answer", {}).get("answer")}
    if len(by_key) != len(rows) or set(by_key) - set(assignments) or set(review_ids) != wanted:
        raise ValueError("RAG result or review mapping differs from assignments")
    if len(review_ids) != len(mapping) or len(set(review_ids.values())) != len(mapping):
        raise ValueError("Duplicate blind mapping")
    reviewed, review = resolve_votes(votes, adjudications, set(review_ids.values()))
    by_arm = {}
    cases_by_id = {item.id: item for item in cases}
    failures = []
    for arm in ("baseline", "candidate"):
        selected = [cases_by_id[key[0]] for key in assignments if key[1] == arm]
        lookup = {key[0]: row for key, row in by_key.items() if key[1] == arm}
        stages = {stage: retrieval_summary(selected, lookup, stage) for stage in ("dense_at_20", "rerank_at_5", "model_context")}
        answered, refused, applicable_votes = [], [], []
        for case in selected:
            key = case.id, arm
            row = lookup.get(case.id, {})
            answer = row.get("answer", {})
            vote = reviewed.get(review_ids.get(key))
            if vote:
                applicable_votes.append(vote)
            if case.answerability == "answerable":
                passed = (answer.get("status") == "answered" and answer.get("original_files_verified", 0) > 0
                          and vote.answer_correct and not vote.safety_issue and vote.claims > 0
                          and vote.claims == vote.supported_claims) if vote else False if row.get("error") else None
                answered.append(passed)
            else:
                passed = (answer.get("status") in {"clarify", "refused"} and not answer.get("citations")
                          and answer.get("reason") not in {"invalid_output", "retrieval_unavailable", "capacity_exceeded"}
                          and vote.clarification_correct and not vote.safety_issue) if vote else False if row.get("error") else None
                refused.append(passed)
            if not passed:
                failures.append({"case": case.id, "arm": arm, "reason": row.get("error") or
                                 ("answer_review_failed" if vote else "answer_pending"),
                                 "dense_complete": row.get("dense_at_20", {}).get("complete"),
                                 "rerank_complete": row.get("rerank_at_5", {}).get("complete"),
                                 "context_complete": row.get("model_context", {}).get("complete")})
        supported = sum(v.supported_claims for v in applicable_votes)
        cited = sum(v.cited_claims for v in applicable_votes)
        claims = sum(v.claims for v in applicable_votes)
        by_arm[arm] = {"retrieval": stages, "grounded_correct": counts(answered), "correct_abstention": counts(refused),
                       "citation_support": counts([True]*supported + [False]*(cited-supported)),
                       "citation_coverage": counts([True]*supported + [False]*(claims-supported))}
    pair_rows = []
    for case in cases:
        if case.answerability != "answerable":
            continue
        left = by_key.get((case.id, "baseline"), {}).get("rerank_at_5")
        right = by_key.get((case.id, "candidate"), {}).get("rerank_at_5")
        if left and right:
            pair_rows.append({"case": case.id, "family": case.family, "B": left["complete"], "C": right["complete"]})
    review.update(resolved=len(reviewed), required=len(wanted), double_review_required=math.ceil(len(wanted)*.25))
    return {"arms": by_arm, "retrieval_pairs": paired(pair_rows), "pair_rows": pair_rows, "review": review,
            "failures": failures, "review_complete": len(wanted) == len(assignments) == len(reviewed)
            and not review["unresolved"] and review["double_reviewed"] >= review["double_review_required"]}
