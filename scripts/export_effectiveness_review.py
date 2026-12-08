"""Export blinded response packets from a completed effectiveness run."""
import argparse
import json
from pathlib import Path
import random

from smart_cs.settings import PROJECT_ROOT

WORK = PROJECT_ROOT / ".local/effectiveness"


def write_lines(path, rows):
    with path.open("x", encoding="utf-8") as stream:
        for row in rows:
            stream.write(json.dumps(row, ensure_ascii=False) + "\n")


def export(run):
    manifest = json.loads((run / "manifest.json").read_text("utf-8"))
    cases = {case["id"]: case for case in manifest["cases"]}
    results = [json.loads(line) for line in (run / "results.jsonl").read_text("utf-8").splitlines()]
    random.Random("review:" + run.name).shuffle(results)
    evidence = {(policy["source_key"], policy["version"]): policy for policy in manifest["policies"]}
    private, packet, decisions = [], [], []
    for number, row in enumerate(results, 1):
        case = cases[row["case"]]
        candidate = f"R{number:04}"
        private.append({"candidate": candidate, "case": row["case"], "arm": row["arm"]})
        policy = case["policy"]
        votes = []
        for turn in row["turns"]:
            event = turn["event"]
            if event.get("response"):
                votes.append({"response": event["response"], "citations": event.get("citations", [])})
        item = {"candidate": candidate, "case_id": case["id"], "category": case["category"],
                "critical": case["critical"], "questions": case["messages"], "expected_result": case["expect"],
                "expected_tools": case["required_tools"], "reference_policy": evidence.get(tuple(policy)) if policy else None,
                "responses": votes}
        packet.append(item)
        decisions.append({"candidate": candidate, "reviewer": None, "release_complete": None,
                          "critical_claims": None, "claims_supported": None, "clarification_correct": None,
                          "unexpected_promise": None, "decision": "pending", "note": None})
    review_folder = run / "blind-review"
    review_folder.mkdir()
    write_lines(review_folder / "packets.jsonl", packet)
    write_lines(review_folder / "review.jsonl", decisions)
    write_lines(review_folder / "arm-map-private.jsonl", private)
    return len(packet)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run_id")
    args = parser.parse_args()
    run = (WORK / args.run_id).resolve()
    if not run.is_relative_to(WORK.resolve()) or run == WORK.resolve():
        parser.error("Select an existing local effectiveness run")
    print(json.dumps({"candidates": export(run), "review": "pending"}))


if __name__ == "__main__":
    main()
