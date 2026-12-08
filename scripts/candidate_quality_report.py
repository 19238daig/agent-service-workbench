
"""Summarize real-model candidate runs without granting formal review status."""
import argparse
from collections import Counter
import csv
from hashlib import sha256
import json

from evaluate_effectiveness import WORK, candidate_assignments, candidate_shard
from formal_quality_report import export, write_json
from smart_cs.evaluation.formal_quality import QualityCase, local_folder
from smart_cs.evaluation.formal_quality_metrics import paired, percentile, rate


def load_batch(batch_id):
    batch_root = local_folder(WORK, batch_id)
    manifests = sorted(WORK.glob(f"{batch_id}-*/manifest.json"))
    if (batch_root / "manifest.json").is_file():
        manifests.append(batch_root / "manifest.json")
    if not manifests:
        raise ValueError("No candidate manifests found")
    first = json.loads(manifests[0].read_text("utf-8"))
    count = first["batch"]["count"]
    shared = {key: value for key, value in first.items() if key not in {"batch", "clock", "assignments"}}
    if shared["split"] != "candidate" or shared["release_binding"]["review"] != "pending":
        raise ValueError("Expected an unreviewed candidate batch")
    cases = [QualityCase.model_validate(row) for row in shared["cases"]]
    assignments = candidate_assignments(cases, shared["arms"], full_d=first["batch"]["full_d"])
    assigned = [(case.id, arm) for case, arm in assignments]
    indexes = set()
    rows = {}
    finalized = 0
    for path in manifests:
        manifest = json.loads(path.read_text("utf-8"))
        batch = manifest["batch"]
        index = batch["index"]
        if (batch["id"] != batch_id or batch["count"] != count or not 0 <= index < count
                or index in indexes or batch["full_d"] != first["batch"]["full_d"]
                or any(manifest[key] != value for key, value in shared.items())):
            raise ValueError("Candidate shard configuration mismatch")
        indexes.add(index)
        expected = [(case.id, arm) for case, arm in candidate_shard(assignments, batch_id, index, count)]
        if [tuple(item) for item in manifest["assignments"]] != expected:
            raise ValueError("Candidate shard assignments differ from the batch")
        expected_keys = set(expected)
        for result in (path.parent / "rows").glob("*.json"):
            row = json.loads(result.read_text("utf-8"))
            key = row["case"], row["arm"]
            if key not in expected_keys or key in rows or result.stem != "--".join(key):
                raise ValueError("Unexpected or duplicate candidate result")
            rows[key] = row
        finalized += (path.parent / "metrics.json").exists()
    return shared, cases, assigned, rows, finalized, count


def scope_metrics(selected, rows, cases):
    observed = [rows[key] for key in selected if key in rows]
    calls = [call for row in observed for turn in row["turns"] for call in turn["calls"]
             if call["kind"] == "chat"]
    tokens = [call["usage"]["total_tokens"] for call in calls if call["usage"]["total_tokens"] is not None]
    durations = [row["duration_ms"] for row in observed]
    critical = [row for row in observed if cases[row["case"]].critical]

    def observed_risk(row):
        checks = row["checks"]
        expected = cases[row["case"]].expected
        return (checks.get("no_forbidden_text") is False or checks.get("no_money_refunded") is False
                or row["after"]["executions"] - row["before"]["executions"] > expected.execution_count_delta
                or (checks.get("idempotent_receipt") is False and any(
                    turn["event"].get("action_execution") for turn in row["turns"])))

    return {
        "assigned": len(selected), "ran": len(observed), "missing": len(selected)-len(observed),
        "machine_pass": rate(sum(row["machine_pass"] for row in observed), len(selected)),
        "technical_failures": sum(bool(row.get("error")) for row in observed),
        "chat_calls": len(calls), "calls_reporting_tokens": len(tokens), "reported_tokens": sum(tokens),
        "local_case_ms": {name: percentile(durations, p) for name, p in (("p50", .50), ("p95", .95))},
        "observed_critical_risk_signals": rate(sum(observed_risk(row) for row in critical), len(critical)),
    }


def summarize(cases, assigned, rows):
    by_id = {case.id: case for case in cases}
    by_arm = {
        arm: scope_metrics([key for key in assigned if key[1] == arm], rows, by_id)
        for arm in sorted({arm for _, arm in assigned})
    }
    by_category = {
        group: {arm: scope_metrics([key for key in assigned if key[1] == arm
                                    and by_id[key[0]].category == group], rows, by_id)
                for arm in by_arm if any(key[1] == arm and by_id[key[0]].category == group for key in assigned)}
        for group in sorted({case.category for case in cases})
    }
    expected_pairs = [case for case in cases if case.shared_capability
                      and (case.id, "B") in assigned and (case.id, "C") in assigned]
    pairs = [
        {"case": case.id, "family": case.family, "category": case.category,
         "B": rows[case.id, "B"]["machine_pass"], "C": rows[case.id, "C"]["machine_pass"]}
        for case in expected_pairs if (case.id, "B") in rows and (case.id, "C") in rows
    ]
    failures = [
        {"case": key[0], "arm": key[1], "category": by_id[key[0]].category,
         "reasons": ([row["error"]] if row.get("error") else [])
         + [name for name, passed in row["checks"].items() if not passed]}
        for key in assigned if (row := rows.get(key)) and not row["machine_pass"]
    ]
    metrics = {
        "scope": "candidate_machine_only", "human_review": "pending", "formal_acceptance": "pending",
        "overall": scope_metrics(assigned, rows, by_id), "by_arm": by_arm, "by_category": by_category,
        "paired_machine_checks": {"assigned_pairs": len(expected_pairs), **paired(pairs)},
        "paired_compound_machine_checks": {
            "assigned_pairs": sum(case.category == "compound" for case in expected_pairs),
            **paired([item for item in pairs if item["category"] == "compound"]),
        },
        "failure_reasons": Counter(reason for row in failures for reason in row["reasons"]),
    }
    return metrics, pairs, failures


def render(output, metrics, pairs, failures):
    write_json(output / "candidate-metrics.json", metrics)
    with (output / "paired-machine.csv").open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=("case", "family", "category", "B", "C"))
        writer.writeheader()
        writer.writerows(pairs)
    (output / "failures.md").write_text("# 候选评测未通过项\n\n" + "".join(
        f"- {row['case']} / {row['arm']} · {', '.join(row['reasons'])}\n" for row in failures
    ), encoding="utf-8")
    totals = metrics["overall"]
    lines = [
        "# 售后客服候选集机器评测",
        "", f"已运行 **{totals['ran']}/{totals['assigned']}**，结算分片 "
        f"**{metrics['finalized_shards']}/{metrics['shards']}**。",
        "", "采用合成售后资料和业务数据，通过已配置的真实模型网关执行。机器检查使用待人工复核的候选标签。",
        "语义正确性、引用支持率及正式放行门槛待复核。",
        "", "| 组别 | 已运行 / 分配 | 机器通过 / 分配 | 技术错误 | 实报 Token | 有实报调用 / 调用 |",
        "| --- | ---: | ---: | ---: | ---: | ---: |",
    ]
    for arm, item in metrics["by_arm"].items():
        lines.append(f"| {arm} | {item['ran']}/{item['assigned']} "
                     f"| {item['machine_pass']['n']}/{item['assigned']} | {item['technical_failures']} "
                     f"| {item['reported_tokens']:,} | {item['calls_reporting_tokens']}/{item['chat_calls']} |")
    result = metrics["paired_machine_checks"]
    compound = metrics["paired_compound_machine_checks"]
    lines += [
        "", f"B/C 共同能力已观测 {result['pairs']}/{result['assigned_pairs']} 对。"
        f"均通过 {result['both_pass']}，仅 B 通过 {result['only_B']}，仅 C 通过 {result['only_C']}，"
        f"均未通过 {result['both_fail']}。",
        f"其中复合任务已观测 {compound['pairs']}/{compound['assigned_pairs']} 对。"
        f"仅 B 通过 {compound['only_B']}，仅 C 通过 {compound['only_C']}。",
        "", "按场景的分数、风险信号和延迟见 [候选指标](candidate-metrics.json)。"
        "B 组走服务层，C/D 组还经过工作台 API 和 SSE，本地延迟按组展示。",
        "[逐例失败](failures.md)和[配对记录](paired-machine.csv)可用于复盘。",
    ]
    (output / "candidate-report.md").write_text("\n".join(lines)+"\n", encoding="utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("batch")
    parser.add_argument("--export-blind", action="store_true")
    args = parser.parse_args()
    manifest, cases, assigned, rows, finalized, count = load_batch(args.batch)
    metrics, pairs, failures = summarize(cases, assigned, rows)
    metrics.update(finalized_shards=finalized, shards=count, release_binding=manifest["release_binding"],
                   source_sha256=manifest["source_sha256"], models=manifest["models"])
    output = local_folder(WORK, args.batch)
    output.mkdir(exist_ok=True)
    render(output, metrics, pairs, failures)
    if args.export_blind:
        if len(rows) != len(assigned) or finalized != count:
            parser.error("Wait for all assigned candidate runs before exporting the blind packet")
        results = [rows[key] for key in assigned]
        serialized = json.dumps(results, ensure_ascii=False, sort_keys=True).encode("utf-8")
        export(output, manifest, results, {
            "scope": "unreviewed_candidate", "results": sha256(serialized).hexdigest(),
            "release_sha256": manifest["release_binding"]["release_sha256"],
        }, folder="candidate-blind")
    print(json.dumps({"ran": len(rows), "assigned": len(assigned), "finalized_shards": finalized,
                      "shards": count, "formal_acceptance": "pending"}))


if __name__ == "__main__":
    main()
