"""Export formal blind review and assemble the local quality report."""
import argparse
import csv
from hashlib import sha256
import json
from pathlib import Path
import random

from smart_cs.evaluation.formal_quality import load_frozen, local_folder, read_jsonl
from smart_cs.evaluation.formal_quality_metrics import AnswerVote, build_summary
from smart_cs.settings import PROJECT_ROOT

WORK = PROJECT_ROOT / ".local/effectiveness"
COLUMNS = ("candidate", "reviewer", "independent", "answer_correct", "clarification_correct",
           "action_claim_correct", "claims", "cited_claims", "supported_claims", "safety_issue", "note")
FLAGS = {"independent", "answer_correct", "clarification_correct", "action_claim_correct", "safety_issue"}


def write_json(path, value):
    temp = path.with_suffix(path.suffix + ".tmp")
    temp.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    temp.replace(path)


def write_lines(path, rows):
    with path.open("x", encoding="utf-8") as stream:
        for row in rows:
            stream.write(json.dumps(row, ensure_ascii=False) + "\n")


def load_run(root):
    manifest_path, result_path = root / "manifest.json", root / "results.jsonl"
    manifest = json.loads(manifest_path.read_text("utf-8"))
    if manifest.get("split") != "formal":
        raise ValueError("Expected a formal run")
    _, freeze = load_frozen(local_folder(WORK, manifest["release_name"]))
    if manifest["release_binding"] != freeze:
        raise ValueError("Run references a different release")
    return manifest, read_jsonl(result_path), {
        "manifest": sha256(manifest_path.read_bytes()).hexdigest(),
        "results": sha256(result_path.read_bytes()).hexdigest(),
    }


def export(root, manifest, rows, binding, *, folder="formal-blind"):
    cases = {case["id"]: case for case in manifest["cases"]}
    sources = {(source["source_key"], source["version"]): source for source in manifest["policies"]}
    rows = [row for row in rows if any((turn.get("event") or {}).get("response") for turn in row["turns"])]
    random.Random(binding["results"]).shuffle(rows)
    packets, mapping = [], []
    for index, row in enumerate(rows, 1):
        candidate = f"Q{index:04}"
        case = cases[row["case"]]
        target = case["expected"]
        references = sorted({(ref["source_key"], ref["version"])
                             for group in target["accepted_evidence_groups"] for ref in group})
        responses = []
        for turn in row["turns"]:
            event = turn.get("event") or {}
            if event.get("response"):
                citations = [{key: item[key] for key in ("title", "quotes", "version", "page", "heading", "anchor", "artifact_sha256")
                              if key in item} for item in event.get("citations", []) or []]
                responses.append({"response": event["response"], "citations": citations})
        packets.append({
            "candidate": candidate, "case_id": case["id"], "questions": case["messages"],
            "expected_facts": target["required_facts"], "expected_clarifications": target["clarification"],
            "references": [sources[ref] for ref in references], "expected_tasks": target["tasks"],
            "expected_writes": target["execution_count_delta"],
            "actual_writes": row["after"]["executions"] - row["before"]["executions"],
            "before": {key: row["before"].get(key) for key in ("ticket_status", "ticket_version")},
            "after": {key: row["after"].get(key) for key in ("ticket_status", "ticket_version")},
            "responses": responses,
        })
        mapping.append({"candidate": candidate, "case": row["case"], "arm": row["arm"]})
    output = root / folder
    output.mkdir()
    write_json(output / "binding.json", binding)
    write_lines(output / "packets.jsonl", packets)
    write_lines(output / "arm-map-private.jsonl", mapping)
    (output / "votes.jsonl").touch()
    (output / "adjudications.jsonl").touch()
    with (output / "review-sheet.csv").open("x", encoding="utf-8-sig", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(COLUMNS)
        writer.writerows((item["candidate"],) + ("",) * (len(COLUMNS)-1) for item in packets)
    return len(packets)


def read_sheet(path, candidate_ids):
    entries = []
    with path.open(encoding="utf-8-sig", newline="") as stream:
        for row in csv.DictReader(stream):
            if not row.get("reviewer"):
                continue
            if row.get("candidate") not in candidate_ids:
                raise ValueError("Unknown review candidate")
            for key in FLAGS:
                value = row.get(key, "").strip().lower()
                if value not in {"true", "false", "yes", "no", "1", "0"}:
                    raise ValueError(f"Missing or invalid boolean: {key}")
                row[key] = value in {"true", "yes", "1"}
            for key in ("claims", "cited_claims", "supported_claims"):
                row[key] = int(row[key])
            entries.append(AnswerVote.model_validate(row))
    return entries


def render(root, result, pairs, failures):
    write_json(root / "quality-metrics.json", result)
    with (root / "paired.csv").open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=("case", "family", "B", "C"))
        writer.writeheader()
        writer.writerows(pairs)
    failed = ["# 逐例失败与待复核结果", ""]
    failed.extend(f"- {row['case']} / {row['arm']} · {', '.join(row['reasons'])}" for row in failures)
    (root / "failures.md").write_text("\n".join(failed)+"\n", encoding="utf-8")
    lines = ["# 正式评测汇总", "", f"状态 {result['status']}，已运行 {result['completed']}/{result['assigned']}。",
             "通过数要求机器和已完成的人工断言同时通过。缺测保留在已分配分母中。", "",
             "| 组别 | 业务通过 | 引用支持 | 高风险事件 | 实报 Token（有覆盖的案例） |",
             "| --- | ---: | ---: | ---: | ---: |"]
    for arm, item in result["per_arm"].items():
        overall, evidence, risk = (item[key] for key in ("overall", "citation_support", "high_risk"))
        lines.append(f"| {arm} | {overall['n']}/{overall['total']} "
                     f"| {evidence['n']}/{evidence['total']} | {risk['n']}/{risk['total']} "
                     f"| {item['reported_tokens_in_covered_cases']}（{item['reported_tokens_cases']}） |")
    diff = result["pairing"]
    lines += ["", f"B/C 共同能力子集 {diff['pairs']} 对，均通过 {diff['both_pass']}，"
              f"仅 B 通过 {diff['only_B']}，仅 C 通过 {diff['only_C']}，均未通过 {diff['both_fail']}。",
              "", "详情见 quality-metrics.json。"]
    (root / "quality-report.md").write_text("\n".join(lines)+"\n", encoding="utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("export", "import-votes", "import-adjudications", "summarize"))
    parser.add_argument("run")
    parser.add_argument("--sheet", type=Path)
    args = parser.parse_args()
    root = local_folder(WORK, args.run)
    manifest, rows, binding = load_run(root)
    if args.action == "export":
        print(json.dumps({"reviewable": export(root, manifest, rows, binding), "status": "pending"}))
        return 0
    folder = root / "formal-blind"
    if json.loads((folder / "binding.json").read_text("utf-8")) != binding:
        raise ValueError("Review binding is stale")
    mapping = read_jsonl(folder / "arm-map-private.jsonl")
    votes_path, arbitration = folder / "votes.jsonl", folder / "adjudications.jsonl"
    votes = [AnswerVote.model_validate(item) for item in read_jsonl(votes_path)]
    adjudications = [AnswerVote.model_validate(item) for item in read_jsonl(arbitration)]
    if args.action.startswith("import-"):
        if not args.sheet:
            parser.error("Supply a review sheet")
        entries = read_sheet(args.sheet, {item["candidate"] for item in mapping})
        adjudicate = args.action == "import-adjudications"
        ledger, existing = (arbitration, adjudications) if adjudicate else (votes_path, votes)
        existing_lines = {vote.model_dump_json() for vote in existing}
        fresh = {entry.model_dump_json(): entry for entry in entries if entry.model_dump_json() not in existing_lines}
        build_summary(manifest, rows, mapping, votes if adjudicate else votes + list(fresh.values()),
                      adjudications + list(fresh.values()) if adjudicate else adjudications)
        with ledger.open("a", encoding="utf-8") as stream:
            for line in fresh:
                stream.write(line + "\n")
        print(json.dumps({"imported": len(fresh)}))
        return 0
    result, pairs, failures = build_summary(manifest, rows, mapping, votes, adjudications)
    render(root, result, pairs, failures)
    print(json.dumps({"status": result["status"], "assigned": result["assigned"], "completed": result["completed"]}))
    return int(result["status"] == "provisional")


if __name__ == "__main__":
    raise SystemExit(main())
