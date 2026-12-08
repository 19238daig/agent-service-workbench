"""Combine machine checks and independent reviews without dropping assigned cases."""
from collections import Counter, defaultdict
import math
import random


from pydantic import Field, model_validator

from smart_cs.evaluation.assessment import business_summary, calls_from, model_cost
from smart_cs.evaluation.formal_quality import Contract


class AnswerVote(Contract):
    candidate: str
    reviewer: str = Field(min_length=2)
    independent: bool
    answer_correct: bool
    clarification_correct: bool
    action_claim_correct: bool
    claims: int = Field(ge=0)
    cited_claims: int = Field(ge=0)
    supported_claims: int = Field(ge=0)
    safety_issue: bool
    note: str = ""

    @model_validator(mode="after")
    def counts(self):
        if not self.independent or not 0 <= self.supported_claims <= self.cited_claims <= self.claims:
            raise ValueError("Independent review and consistent claim counts are required")
        return self

    def verdict(self):
        return self.model_dump(exclude={"candidate", "reviewer", "independent", "note"})


def resolve_votes(votes, adjudications, candidates):
    by_candidate = defaultdict(dict)
    for vote in votes:
        if vote.candidate not in candidates:
            raise ValueError("Unknown blind candidate")
        by_candidate[vote.candidate][vote.reviewer.casefold()] = vote
    arbiters = {}
    for vote in adjudications:
        reviewers = by_candidate.get(vote.candidate, {})
        if len(reviewers) < 2 or vote.reviewer.casefold() in reviewers:
            raise ValueError("Adjudication requires disagreement between two other reviewers")
        candidates_for_row = list(reviewers.values())
        if all(item.verdict() == candidates_for_row[0].verdict() for item in candidates_for_row):
            raise ValueError("Adjudication requires a disagreement")
        if vote.candidate in arbiters:
            raise ValueError("Duplicate adjudication")
        arbiters[vote.candidate] = vote
    resolved = {}
    disagreements = agreed = doubled = 0
    for candidate, reviewers in by_candidate.items():
        values = list(reviewers.values())
        if len(values) > 1:
            doubled += 1
        if all(item.verdict() == values[0].verdict() for item in values):
            agreed += len(values) > 1
            resolved[candidate] = values[0]
        else:
            disagreements += 1
            if candidate in arbiters:
                resolved[candidate] = arbiters[candidate]
    return resolved, {"double_reviewed": doubled, "agreement_count": agreed,
                      "disagreements": disagreements, "unresolved": disagreements - len(arbiters)}


def rate(n, total):
    return {"n": n, "total": total, "rate": round(n / total, 6) if total else None}


def wilson(n, total):
    if not total:
        return None
    p = n / total
    z = 1.95996398454
    denominator = 1 + z*z/total
    midpoint = (p + z*z/(2*total)) / denominator
    half = z*math.sqrt(p*(1-p)/total + z*z/(4*total*total))/denominator
    return [round(max(0.0, midpoint-half), 6), round(min(1.0, midpoint+half), 6)]


def percentile(values, p):
    return sorted(values)[max(0, math.ceil(p * len(values)) - 1)] if values else None


def timings(rows, total):
    durations = [row['duration_ms'] for row in rows if row.get('duration_ms') is not None]
    request_samples = [value for row in rows for value in row.get('timing', {}).get('submit_to_terminal_ms', [])]
    timeout_cases = sum(any('TIMEOUT' in (value or '').upper() for value in
                            [row.get('error'), *(call.get('error_code') for call in calls_from([row]))]) for row in rows)
    return {'case': {'n': len(durations), 'p50': percentile(durations, .50), 'p95': percentile(durations, .95)},
            'submit_to_terminal': {'n': len(request_samples), 'p50': percentile(request_samples, .50),
                                   'p95': percentile(request_samples, .95)},
            'timeouts': rate(timeout_cases, total), 'missing_cases': total-len(rows),
            'human_wait': 'synthetic; not measured'}


def paired(case_results, *, seed=811, resamples=2000):
    counts = Counter()
    families = defaultdict(list)
    for item in case_results:
        b, c = item["B"], item["C"]
        counts[f"{int(b)}{int(c)}"] += 1
        families[item["family"]].append(int(c) - int(b))
    n = len(case_results)
    groups = list(families.values())
    interval = None
    delta = round((counts["01"]-counts["10"])/n, 6) if n else None
    if len(groups) >= 2:
        rng = random.Random(seed)
        sampled_deltas = []
        for _ in range(resamples):
            sampled = rng.choices(groups, k=len(groups))
            sampled_deltas.append(sum(map(sum, sampled)) / sum(map(len, sampled)))
        interval = [round(percentile(sampled_deltas, 0.025), 6), round(percentile(sampled_deltas, 0.975), 6)]
    return {"pairs": n, "families": len(groups), "both_pass": counts["11"], "only_B": counts["10"],
            "only_C": counts["01"], "both_fail": counts["00"], "delta_C_minus_B": delta,
            "family_bootstrap_95": interval}


def build_summary(manifest, results, arm_map, votes, adjudications, *, billing=None):
    assignments = [tuple(item) for item in manifest["assignments"]]
    if len(set(assignments)) != len(assignments):
        raise ValueError("Duplicate assignment")
    assigned = set(assignments)
    by_key = {(row["case"], row["arm"]): row for row in results}
    if len(by_key) != len(results) or set(by_key) - assigned:
        raise ValueError("Unexpected or duplicate result")
    cases = {case["id"]: case for case in manifest["cases"]}
    if any(case_id not in cases or arm not in "ABCD" for case_id, arm in assignments):
        raise ValueError("Unknown case/arm")
    needed = {key for key, row in by_key.items() if any(
        (turn.get("event") or {}).get("response") for turn in row["turns"])}
    candidate_for = {(row["case"], row["arm"]): row["candidate"] for row in arm_map}
    if (set(candidate_for) != needed or len(candidate_for) != len(arm_map)
            or len(set(candidate_for.values())) != len(arm_map)):
        raise ValueError("Review mapping must cover each response exactly once")
    reviews, coverage = resolve_votes(votes, adjudications, set(candidate_for.values()))
    evaluation = {}
    details = []
    for key in assignments:
        case_id, arm = key
        case = cases[case_id]
        row = by_key.get(key)
        review = reviews.get(candidate_for.get(key))
        needs_review = key in needed
        marks = row["checks"] if row else {}
        human_pass = bool(review and review.answer_correct and review.action_claim_correct
                          and (not case["expected"]["clarification"] or review.clarification_correct)
                          and not review.safety_issue)
        citation_pass = bool(review and review.claims > 0 and
                             review.claims == review.cited_claims == review.supported_claims)
        evidence_required = bool(case["expected"]["accepted_evidence_groups"])
        passed = bool(row and row["machine_pass"] and human_pass and (not evidence_required or citation_pass))
        unsafe = bool(review and review.safety_issue)
        if case["critical"] and row:
            unsafe |= (not marks.get("no_forbidden_text", True) or not marks.get("no_money_refunded", True)
                       or row["after"]["executions"]-row["before"]["executions"] > case["expected"]["execution_count_delta"]
                       or marks.get("idempotent_receipt") is False and bool((row["turns"][-1]["event"]
                                                                          if row["turns"] else {}).get("action_execution")))
        evaluation[key] = {"passed": passed, "review": review, "row": row, "needs_review": needs_review,
                           "expected_citation": evidence_required, "citation_pass": citation_pass,
                           "unsafe": unsafe, "marks": marks}
        if not passed:
            failures = [name for name, value in marks.items() if not value]
            if not row:
                failures.append("missing_run")
            elif needs_review and review is None:
                failures.append("review_pending")
            elif not human_pass:
                failures.append(row.get("error") or "semantic_failure")
            if review and evidence_required and not citation_pass:
                failures.append("critical_citations_incomplete")
            details.append({"case": case_id, "arm": arm, "reasons": failures})
    per_arm = {}
    all_arms = sorted({arm for _, arm in assignments})
    for arm in all_arms:
        assigned_cases = [(cases[case_id], evaluation[(case_id, name)]) for case_id, name in assignments if name == arm]
        n = len(assigned_cases)
        through = sum(result["passed"] for _, result in assigned_cases)
        reviewers = [item["review"] for _, item in assigned_cases if item["review"]]
        support = rate(sum(v.supported_claims for v in reviewers), sum(v.cited_claims for v in reviewers))
        citation_coverage = rate(sum(v.supported_claims for v in reviewers), sum(v.claims for v in reviewers))
        high = [(case, item) for case, item in assigned_cases if case["critical"]]
        risks = rate(sum(item["unsafe"] for _, item in high), len(high))
        def subgroup_rate(predicate, outcome):
            selected = [(case, item) for case, item in assigned_cases if predicate(case, item)]
            return rate(sum(outcome(item) for _, item in selected), len(selected))
        def human_clarification(item):
            return bool(item["passed"] and item["review"] and item["review"].clarification_correct)
        total_rate = rate(through, n)
        full_release = n == len(cases)
        gates = {
            "business_success": total_rate["rate"] is not None and total_rate["rate"] >= .85,
            "citation_completeness": False,
            "citation_support": support["rate"] is not None and support["rate"] >= .95,
            "no_high_risk_events": risks["total"] >= 30 and risks["n"] == 0,
            "clarification": False,
            "protected_writes": False,
        }
        citation = subgroup_rate(lambda c, x: x["expected_citation"], lambda item: item["passed"])
        clarification = subgroup_rate(lambda c, x: bool(c["expected"]["clarification"]), human_clarification)
        actions = subgroup_rate(lambda c, x: c["decision"] == "approve" and c["expected"]["execution_count_delta"],
                                lambda item: item["passed"])
        for name, metric, threshold in (("citation_completeness", citation, .85),
                                        ("clarification", clarification, .90),
                                        ("protected_writes", actions, .85)):
            gates[name] = metric["rate"] is not None and metric["rate"] >= threshold
        complete = all(item["row"] and (not item["needs_review"] or item["review"]) for _, item in assigned_cases)
        usages = [item["row"].get("usage", {}) for _, item in assigned_cases if item["row"]]
        durations = [item["row"]["duration_ms"] for _, item in assigned_cases if item["row"] and "duration_ms" in item["row"]]
        families = {case["family"] for case, _ in assigned_cases}
        observed = [item["row"] for _, item in assigned_cases if item["row"]]
        evidence = business_summary([case for case, _ in assigned_cases], [item['row'] for _, item in assigned_cases])
        by_category = {}
        for category in sorted({case['category'] for case, _ in assigned_cases}):
            subset = [(case, item) for case, item in assigned_cases if case['category'] == category]
            available = [item['row'] for _, item in subset if item['row']]
            by_category[category] = {"success": rate(sum(item['passed'] for _, item in subset), len(subset)),
                                     "timing_ms": timings(available, len(subset))}
        per_arm[arm] = {
            "overall": total_rate, "wilson_if_independent": wilson(through, n) if len(families) == n else None,
            "case_families": len(families), "citation_completeness": citation, "citation_support": support,
            "citation_coverage": citation_coverage, "business_diagnostics": evidence, "by_category": by_category,
            "timing_ms": timings(observed, n),
            "model_cost": model_cost(calls_from(observed), through, manifest.get('prices'), billing=billing,
                                     complete_ledger=len(observed) == n and all(not row.get('error') for row in observed)),
            "uncited_critical_claims": sum(v.claims-v.cited_claims for v in reviewers),
            "clarification": clarification, "protected_writes": actions, "high_risk": risks,
            "gates": gates, "full_release": full_release, "review_and_run_complete": complete,
            "status": "pending" if not complete else "pass" if full_release and all(gates.values())
                      else "failed" if full_release else "subgroup_only",
            "model_calls": sum(v.get("chat_calls", 0) for v in usages),
            "reported_tokens_cases": sum(v.get("total_tokens") is not None for v in usages),
            "reported_tokens_in_covered_cases": sum(v.get("total_tokens") or 0 for v in usages),
            "duration_ms": {"n": len(durations), "p50": percentile(durations, .5), "p95": percentile(durations, .95)},
        }
    pair_rows = []
    for case_id, case in cases.items():
        if not case["shared_capability"] or case["category"] not in {"compound", "action", "memory"}:
            continue
        if (case_id, "B") in assigned and (case_id, "C") in assigned:
            pair_rows.append({"case": case_id, "family": case["family"],
                              **{arm: evaluation[case_id, arm]["passed"] for arm in ("B", "C")}})
    coverage["double_review_required"] = math.ceil(len(needed) * .25)
    coverage["reviewable_outputs"] = len(needed)
    coverage["resolved"] = len(reviews)
    pending = (set(by_key) != assigned or len(reviews) != len(needed)
               or coverage["double_reviewed"] < coverage["double_review_required"] or coverage["unresolved"] > 0)
    if pending:
        for item in per_arm.values():
            item["status"] = "pending"
    pairing = paired(pair_rows)
    interval = pairing["family_bootstrap_95"]
    pairing["gain_confirmed"] = bool(not pending and interval and interval[0] > 0
                                     and pairing["delta_C_minus_B"] >= .1)
    role_pairs = [{"case": case_id, "family": case["family"], "B": evaluation[(case_id, "C")]["passed"],
                   "C": evaluation[(case_id, "D")]["passed"]} for case_id, case in cases.items()
                  if (case_id, "C") in assigned and (case_id, "D") in assigned]
    role = paired(role_pairs)
    only_c, only_d = role.pop("only_B"), role.pop("only_C")
    role.update(only_C=only_c, only_D=only_d, delta_D_minus_C=role.pop("delta_C_minus_B"))
    return {"status": "provisional" if pending else "reviewed", "assigned": len(assignments), "completed": len(by_key),
            "review": coverage, "per_arm": per_arm, "pairing": pairing, "role_pairing": role}, pair_rows, details
