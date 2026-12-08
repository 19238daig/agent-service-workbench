"""Run the 48-case decision-layer Agent benchmark.

Examples:
    python scripts/run_agent_benchmark.py --mode fake --config current --limit 8
    python scripts/run_agent_benchmark.py --mode live --config all

Reports go to .local/benchmark/<timestamp>/ and are intentionally not committed.
"""
from __future__ import annotations

import argparse
import asyncio
import json
from datetime import datetime, timezone
from pathlib import Path

from dotenv import load_dotenv

from smart_cs.benchmark.runner import run, write_report
from smart_cs.settings import ENV_PATH, PROJECT_ROOT


def aggregate(runs: list[dict]) -> dict:
    keys = ["task_success", "route_accuracy", "tool_accuracy", "argument_accuracy",
            "state_accuracy", "ask_accuracy", "block_recall", "false_block_rate", "errors"]
    summary = {}
    for key in keys:
        values = [run["summary"][key] for run in runs if run["summary"].get(key) is not None]
        summary[key] = {
            "mean": sum(values) / len(values) if values else None,
            "min": min(values) if values else None,
            "max": max(values) if values else None,
            "values": values,
        }
    return {"runs": len(runs), "metrics": summary}


async def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", choices=["current", "raw", "single", "all"], default="current")
    parser.add_argument("--mode", choices=["fake", "live"], default="fake")
    parser.add_argument("--limit", type=int, default=None)
    parser.add_argument("--only", default=None, help="comma-separated case ids")
    parser.add_argument("--repeat", type=int, default=1)
    parser.add_argument("--output", default=None)
    args = parser.parse_args()
    load_dotenv(ENV_PATH)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    folder = Path(args.output) if args.output else PROJECT_ROOT / ".local" / "benchmark" / stamp
    configs = ["current", "raw", "single"] if args.config == "all" else [args.config]
    all_runs = {}
    for config in configs:
        runs = []
        for index in range(1, max(1, args.repeat) + 1):
            payload = await run(config, fake=args.mode == "fake", limit=args.limit,
                                only=[item.strip() for item in args.only.split(",")] if args.only else None)
            suffix = f"-run{index}" if args.repeat > 1 else ""
            json_path, md_path = write_report(payload, folder / f"{config}{suffix}.json")
            runs.append(payload)
            print(f"{config} run {index}/{args.repeat}: success={payload['summary']['task_success']:.3f} "
                  f"route={payload['summary']['route_accuracy']:.3f} "
                  f"tool={payload['summary']['tool_accuracy']:.3f} "
                  f"errors={payload['summary']['errors']}")
            print(f"  JSON: {json_path}\n  MD:   {md_path}")
        all_runs[config] = runs
        if args.repeat > 1:
            aggregated = aggregate(runs)
            (folder / f"{config}-repeat.json").write_text(
                json.dumps({"config": config, "mode": args.mode, **aggregated}, ensure_ascii=False, indent=2),
                encoding="utf-8")
            print(f"{config} repeat: success mean={aggregated['metrics']['task_success']['mean']:.3f} "
                  f"range={aggregated['metrics']['task_success']['min']:.3f}-{aggregated['metrics']['task_success']['max']:.3f}")
    if len(configs) > 1:
        combined = {"mode": args.mode, "limit": args.limit, "repeat": args.repeat,
                    "summaries": {config: runs[-1]["summary"] for config, runs in all_runs.items()},
                    "aggregate": {config: aggregate(runs) for config, runs in all_runs.items()}}
        (folder / "summary.json").write_text(json.dumps(combined, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"combined: {folder / 'summary.json'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))