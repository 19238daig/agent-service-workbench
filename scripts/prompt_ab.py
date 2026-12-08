"""Compare two prompt versions on the frozen intent test split.

Example:
    python scripts/prompt_ab.py --versions v1,v2 --limit 50
    python scripts/prompt_ab.py --versions v1,v2 --fake --limit 8

The script only reads the frozen dataset. It never writes labels back and never
uses the test split for prompt tuning; report it as a candidate-label diagnostic.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
from datetime import datetime, timezone
from pathlib import Path
from statistics import mean
from time import perf_counter

from dotenv import load_dotenv
from langchain_core.language_models.fake_chat_models import FakeListChatModel
from langchain_core.messages import AIMessage, HumanMessage

from smart_cs.agents.intent_router import IntentRouterAgent
from smart_cs.evaluation.v2_metrics import classification
from smart_cs.prompts import reload_prompts
from smart_cs.schemas.tasks import PROTOCOL
from smart_cs.settings import ENV_PATH, PROJECT_ROOT

DATASET = PROJECT_ROOT / "data" / "evaluation-agent-candidates-v2" / "intent" / "test.jsonl"
FAKE_RESPONSE = {
    "primary_intent": "consultation",
    "secondary_intent": "policy",
    "confidence": 0.9,
    "entities": {},
    "suggested_agent": "knowledge_rag",
    "tasks": [],
    "slots": {},
}


def load_cases(limit: int | None) -> list[dict]:
    rows = [json.loads(line) for line in DATASET.read_text(encoding="utf-8").splitlines() if line.strip()]
    return rows[:limit] if limit else rows


def history_messages(entries: list[dict]) -> list:
    messages = []
    for entry in entries:
        content = entry.get("content", "")
        messages.append(AIMessage(content=content) if entry.get("role") == "assistant" else HumanMessage(content=content))
    return messages


def predicted_route(result) -> str:
    if getattr(result, "primary_intent", None) is not None:
        primary = getattr(result.primary_intent, "value", result.primary_intent)
        if primary == "unknown" or result.confidence < 0.5:
            return "clarification"
    return result.suggested_agent


def evaluate_rows(cases: list[dict], results: list[dict], version: str) -> dict:
    rows = []
    for case, result in zip(cases, results):
        predicted = result.get("predicted_route", "error")
        allowed = case.get("allowed_routes") or [case["expected_route"]]
        rows.append({
            "status": "evaluated" if not result.get("format_error") else "error",
            "allowed_routes": allowed,
            "expected_route": case["expected_route"],
            "predicted_route": predicted,
            "route_correct": predicted in allowed,
            "model_format_error": bool(result.get("format_error")),
            "joint_correct": bool(result.get("joint_correct")),
            "tasks_correct": bool(result.get("tasks_correct")),
            "entities_correct": bool(result.get("entities_correct")),
            "group_id": case["group_id"],
            "duration_ms": result.get("duration_ms", 0),
        })
    summary = classification(rows)
    latencies = sorted(row["duration_ms"] for row in rows if row["status"] == "evaluated")
    summary["p95_latency_ms"] = latencies[min(len(latencies) - 1, int((len(latencies) - 1) * 0.95))] if latencies else None
    summary["mean_latency_ms"] = mean(latencies) if latencies else None
    summary["version"] = version
    return summary


async def run_version(version: str, cases: list[dict], fake: bool) -> dict:
    os.environ["PROMPT_VERSION_INTENT_ROUTER"] = version
    reload_prompts()
    if fake:
        model = FakeListChatModel(responses=[json.dumps(FAKE_RESPONSE, ensure_ascii=False)] * max(1, len(cases)))
    else:
        from smart_cs.models import build_agent_models
        model = build_agent_models()["intent_router"]
    agent = IntentRouterAgent(model)
    results = []
    for case in cases:
        started = perf_counter()
        result = {"format_error": False, "joint_correct": False, "tasks_correct": False, "entities_correct": False}
        try:
            classified = await agent.classify(case["message"], history_messages(case.get("history", [])), protocol=PROTOCOL)
            result["predicted_route"] = predicted_route(classified)
            result["tasks_correct"] = sorted(classified.tasks) == sorted(case.get("required_tasks", []))
            expected_entities = case.get("expected_entities", {})
            result["entities_correct"] = all(classified.entities.get(key) == value for key, value in expected_entities.items())
            result["joint_correct"] = (
                result["predicted_route"] in (case.get("allowed_routes") or [case["expected_route"]])
                and result["tasks_correct"]
                and result["entities_correct"]
            )
        except Exception as error:  # keep errors in the denominator
            result["format_error"] = True
            result["error_type"] = type(error).__name__
        result["duration_ms"] = round((perf_counter() - started) * 1000, 1)
        results.append(result)
    return evaluate_rows(cases, results, version)


def markdown(summaries: list[dict]) -> str:
    lines = [
        "| 版本 | 样本 | 已评估 | 路由准确率（含错误） | 单路由宏 F1 | 联合正确率 | 格式错误 | p95 延迟 (ms) |",
        "|---|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for item in summaries:
        def pct(value):
            return "—" if value is None else f"{value * 100:.2f}%"

        latency = item["p95_latency_ms"]
        latency_text = "—" if latency is None else f"{latency:.1f}"
        lines.append(
            f"| {item['version']} | {item['selected']} | {item['evaluated']} | "
            f"{pct(item['route_accuracy_including_errors'])} | {pct(item['macro_f1_evaluated_single_route'])} | "
            f"{pct(item['joint_route_tasks_entities_including_errors'])} | {item['invalid_model_format']} | "
            f"{latency_text} |"
        )
    lines.append("")
    lines.append("> 标签为候选标注（`review_status=pending_human_review`），不是人工金标；结果仅用于 Prompt 版本间的方向性比较。")
    return "\n".join(lines)


async def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--versions", default="v1,v2")
    parser.add_argument("--limit", type=int, default=None)
    parser.add_argument("--fake", action="store_true", help="use a fixed fake model for a smoke test")
    parser.add_argument("--output", default=None)
    args = parser.parse_args()
    load_dotenv(ENV_PATH)
    cases = load_cases(args.limit)
    summaries = []
    try:
        for version in [item.strip() for item in args.versions.split(",") if item.strip()]:
            summaries.append(await run_version(version, cases, args.fake))
    finally:
        os.environ.pop("PROMPT_VERSION_INTENT_ROUTER", None)
        reload_prompts()
    output = Path(args.output) if args.output else (
        PROJECT_ROOT / ".local" / "prompt-ab" / f"{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}.json"
    )
    output.parent.mkdir(parents=True, exist_ok=True)
    payload = {"dataset": str(DATASET.relative_to(PROJECT_ROOT)), "cases": len(cases), "fake": args.fake,
               "candidate_labels": True, "human_gold": False, "summaries": summaries}
    output.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    report = output.with_suffix(".md")
    report.write_text(markdown(summaries), encoding="utf-8")
    print(markdown(summaries))
    print(f"\nJSON: {output}\nMD:   {report}")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))