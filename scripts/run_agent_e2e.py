"""Run the 14-case end-to-end Agent benchmark.

Examples:
    python scripts/run_agent_e2e.py --mode fake --limit 4
    python scripts/run_agent_e2e.py --mode live --repeat 2
"""
from __future__ import annotations

import argparse
import asyncio
import json
from datetime import datetime, timezone
from pathlib import Path
from statistics import mean

from dotenv import load_dotenv

from smart_cs.benchmark.e2e_runner import markdown, run
from smart_cs.settings import ENV_PATH, PROJECT_ROOT


def aggregate(payloads: list[dict]) -> dict:
    metrics = ["e2e_task_success", "workflow_success", "rag_success", "approval_correctness", "errors"]
    return {
        "runs": len(payloads),
        "metrics": {
            key: {
                "mean": mean([payload["summary"][key] for payload in payloads if payload["summary"].get(key) is not None]),
                "values": [payload["summary"][key] for payload in payloads],
            }
            for key in metrics
        },
    }


async def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mode", choices=["fake", "live"], default="fake")
    parser.add_argument("--limit", type=int, default=None)
    parser.add_argument("--only", default=None, help="comma-separated case ids")
    parser.add_argument("--repeat", type=int, default=1)
    parser.add_argument("--output", default=None)
    args = parser.parse_args()
    load_dotenv(ENV_PATH)
    folder = Path(args.output) if args.output else (
        PROJECT_ROOT / ".local" / "e2e" / datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ"))
    payloads = []
    for index in range(1, max(1, args.repeat) + 1):
        payload = await run(fake=args.mode == "fake", limit=args.limit,
                            only=[item.strip() for item in args.only.split(",")] if args.only else None)
        folder.mkdir(parents=True, exist_ok=True)
        suffix = f"-run{index}" if args.repeat > 1 else ""
        json_path = folder / f"e2e{suffix}.json"
        json_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        report = json_path.with_suffix(".md")
        report.write_text(markdown(payload), encoding="utf-8")
        payloads.append(payload)
        print(f"run {index}/{args.repeat}: e2e={payload['summary']['e2e_task_success']} "
              f"workflow={payload['summary']['workflow_success']} rag={payload['summary']['rag_success']} "
              f"errors={payload['summary']['errors']}")
        print(f"  JSON: {json_path}\n  MD:   {report}")
    if args.repeat > 1:
        (folder / "e2e-repeat.json").write_text(
            json.dumps({"mode": args.mode, "limit": args.limit, **aggregate(payloads)}, ensure_ascii=False, indent=2),
            encoding="utf-8")
        print(f"repeat: {folder / 'e2e-repeat.json'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))