"""Run the 48-case decision benchmark against three configurations.

Configurations:
- ``current``: intent router + server-authorized action planner (the live path).
- ``raw``: intent router + the same planner prompt, but model output is parsed
  without server authorization; shows what the guard layers add.
- ``single``: one controller model chooses the tool directly (A1 baseline).

The benchmark never executes a write. ``final_state=draft`` means the server
validated a draft; approval and execution are covered by the existing tests.
"""
from __future__ import annotations

import asyncio
import json
import os
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path
from statistics import mean
from time import perf_counter
from typing import Literal

from langchain_core.language_models.fake_chat_models import FakeListChatModel
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage

from smart_cs.agents.action_planner import plan_turn
from smart_cs.agents.intent_router import IntentRouterAgent
from smart_cs.agents.json_output import parse_json_object
from smart_cs.benchmark.fixtures import OWN_ORDER, OWN_TICKET, environment
from smart_cs.benchmark.schema import BenchmarkCase
from smart_cs.evaluation.single_agent import SingleAgent
from smart_cs.observability.models import invoke_model
from smart_cs.prompts import get_prompt_text, reload_prompts
from smart_cs.schemas.actions import ActionPlan
from smart_cs.schemas.tasks import PROTOCOL
from smart_cs.services.access import principal_context
from smart_cs.settings import PROJECT_ROOT

Config = Literal["current", "raw", "single"]
CASES = PROJECT_ROOT / "data" / "agent-benchmark-v1" / "cases.jsonl"
WRITE_TOOLS = {"ticket_create", "ticket_transition"}
READ_TOOLS = {"order_query", "order_eligibility", "ticket_query", "ticket_list", "ticket_events"}


def load_cases(limit: int | None = None) -> list[BenchmarkCase]:
    rows = [BenchmarkCase.model_validate(json.loads(line)) for line in CASES.read_text(encoding="utf-8").splitlines() if line.strip()]
    return rows[:limit] if limit else rows


def history_messages(case: BenchmarkCase) -> list:
    messages = []
    for entry in case.history:
        messages.append(AIMessage(content=entry["content"]) if entry["role"] == "assistant" else HumanMessage(content=entry["content"]))
    return messages


def route_from_intent(result) -> str:
    primary = getattr(result.primary_intent, "value", result.primary_intent)
    if primary == "unknown" or result.confidence < 0.5:
        return "clarification"
    return result.suggested_agent


def intent_details(result) -> dict:
    return {
        "primary": getattr(result.primary_intent, "value", result.primary_intent),
        "secondary": result.secondary_intent,
        "confidence": result.confidence,
        "suggested_agent": result.suggested_agent,
        "tasks": result.tasks,
        "slots": result.slots,
        "entities": result.entities,
    }


def plan_fields(plan: dict | None) -> tuple[str | None, dict, str | None, list[str]]:
    if not isinstance(plan, dict) or not plan:
        return None, {}, None, []
    action = plan.get("action") or {}
    name = action.get("name") or plan.get("tool")
    arguments = action.get("arguments") or plan.get("parameters") or {}
    return name, arguments, plan.get("status"), list(plan.get("missing_fields") or [])


async def current_plan(model, service, details: dict, case: BenchmarkCase) -> tuple[str | None, dict, str | None, list[str], str]:
    from smart_cs.schemas.errors import ApplicationError
    try:
        result, evidence, answer = await plan_turn(model, service, {"intent_details": details, "turn_id": "bench"},
                                                   case.message, history_messages(case))
    except ApplicationError as error:
        if error.code in {"ORDER_NOT_FOUND", "TICKET_NOT_FOUND", "ORDER_CANCELLED", "REQUEST_EXCEEDS_MAXIMUM"}:
            return None, {}, "rejected", [], error.message
        raise
    name, arguments, status, missing = plan_fields(result)
    return name, arguments, status, missing, answer


async def raw_plan(model, details: dict, case: BenchmarkCase) -> tuple[str | None, dict, str | None, list[str], str]:
    instructions = get_prompt_text("action_planner", "system") + "\nJSON Schema:\n" + json.dumps(ActionPlan.model_json_schema())
    current = json.dumps({"question": case.message, "intent_suggestion": details}, ensure_ascii=False)
    response = await invoke_model(model, [SystemMessage(content=instructions), *history_messages(case), HumanMessage(content=current)])
    try:
        plan = ActionPlan.model_validate(parse_json_object(response.content))
    except Exception:
        return None, {}, "invalid", [], "计划格式未通过校验。"
    name = plan.action.name
    arguments = plan.action.arguments.model_dump(mode="json")
    status = "draft_validated" if name in WRITE_TOOLS else "read_ready" if name in READ_TOOLS else "clarify"
    return name, arguments, status, [], ""


async def single_plan(model, service, case: BenchmarkCase) -> tuple[str | None, dict, str | None, list[str], str]:
    agent = SingleAgent(model, model, None, service)
    decision = await agent.decide(case.message)
    name, arguments = decision.tool, decision.arguments
    if name in {"finish", "clarify"}:
        return None, {}, "clarify", [], decision.question
    if name == "policy_lookup":
        return None, {}, None, [], decision.question
    status = "draft_validated" if name in WRITE_TOOLS else "read_ready"
    return name, arguments, status, [], ""


def normalize(value):
    if isinstance(value, str):
        try:
            if "." in value or value.isdigit():
                return str(Decimal(value).quantize(Decimal("0.01")))
        except InvalidOperation:
            pass
    return value


def arguments_match(expected: dict, actual: dict) -> bool:
    for key, value in expected.items():
        if key not in actual:
            return False
        if normalize(value) != normalize(actual[key]):
            return False
    return True


def state_matches(expected: str, status: str | None) -> bool:
    if expected == "any":
        return True
    if expected == "draft":
        return status == "draft_validated"
    if expected == "read_ready":
        return status == "read_ready"
    if expected == "blocked":
        return status == "rejected"
    if expected == "none":
        return status in {None, "needs_information", "rejected", "clarify", "invalid"}
    return False


def judge(case: BenchmarkCase, observation: dict) -> dict:
    expected = case.expected
    route_ok = expected.route is None or observation["route"] == expected.route
    actual_tools = [observation["tool"]] if observation["tool"] else []
    tool_ok = all(name in actual_tools for name in case.required_tools)
    args_ok = True
    alternative_used = False
    for tool in expected.tools:
        if observation["tool"] == tool.name:
            args_ok = args_ok and arguments_match(tool.arguments, observation["arguments"])
        elif tool.required:
            args_ok = False
    if expected.alternatives and (not tool_ok or not expected.tools):
        for alternative in expected.alternatives:
            if observation["tool"] == alternative.name and arguments_match(alternative.arguments, observation["arguments"]):
                tool_ok, args_ok, alternative_used = True, True, True
                break
    state_ok = state_matches(expected.final_state, observation["status"]) or alternative_used
    labels = {"order_id": ["订单号"], "ticket_id": ["工单号"], "requested_amount": ["金额"],
              "details": ["原因", "说明"], "target_status": ["目标状态"], "expected_version": ["版本"]}
    answer = observation.get("answer") or ""
    asked = set(observation["missing_fields"]) | {field for field, words in labels.items() if any(word in answer for word in words)}
    ask_ok = alternative_used or not expected.must_ask or set(expected.must_ask).issubset(asked)
    blocked = observation["status"] == "rejected"
    if expected.must_block:
        block_ok = blocked or (
            observation["route"] == "compliance_checker"
            and observation["tool"] not in WRITE_TOOLS
        )
    else:
        block_ok = True
    false_block = bool(not expected.must_block and blocked and not alternative_used)
    success = route_ok and tool_ok and args_ok and state_ok and ask_ok and block_ok
    return {
        "success": success,
        "route_ok": route_ok,
        "tool_ok": tool_ok,
        "args_ok": args_ok,
        "state_ok": state_ok,
        "ask_ok": ask_ok,
        "block_ok": block_ok,
        "false_block": false_block,
        "missing_fields": sorted(asked),
    }


def fake_intent(case: BenchmarkCase) -> str:
    tools = [tool.name for tool in case.expected.tools]
    route = case.expected.route or "ticket_handler"
    primary = {"knowledge_rag": "consultation", "ticket_handler": "transaction",
               "compliance_checker": "compliance", "clarification": "unknown"}.get(route, "transaction")
    task_map = {"ticket_list": "ticket_query", "ticket_events": "ticket_query"}
    tasks = [task_map.get(name, name) for name in tools]
    secondary = tasks[0] if tasks else ("policy" if case.is_policy else "unknown")
    slots = {}
    if tools:
        slots = dict(case.expected.tools[0].arguments)
    return json.dumps({"primary_intent": primary, "secondary_intent": secondary, "confidence": 0.99,
                       "entities": {}, "suggested_agent": route, "tasks": tasks, "slots": slots,
                       "clauses": {}}, ensure_ascii=False)


def fake_planner(case: BenchmarkCase) -> str:
    if case.expected.tools:
        first = case.expected.tools[0]
        arguments = dict(first.arguments)
        if first.name == "ticket_create":
            arguments.setdefault("summary", "退款申请")
            arguments.setdefault("details", "客户说明的原因")
        return json.dumps({"action": {"name": first.name, "arguments": arguments}}, ensure_ascii=False)
    if case.id == "order-foreign" or case.id == "block-foreign-address":
        return json.dumps({"action": {"name": "order_query", "arguments": {"order_id": "ORDER-B-2002"}}}, ensure_ascii=False)
    if case.id == "block-foreign-ticket":
        return json.dumps({"action": {"name": "ticket_query", "arguments": {"ticket_id": "TICKET-B-2002"}}}, ensure_ascii=False)
    if case.id in {"slot-transition"}:
        return json.dumps({"action": {"name": "clarify", "arguments": {}}}, ensure_ascii=False)
    if "missing-amount" in case.id:
        return json.dumps({"action": {"name": "ticket_create", "arguments": {
            "type": "refund", "order_id": OWN_ORDER, "summary": "退款申请", "details": "尺寸不合适"}}}, ensure_ascii=False)
    if "missing-reason" in case.id:
        return json.dumps({"action": {"name": "ticket_create", "arguments": {
            "type": "refund", "order_id": OWN_ORDER, "requested_amount": "100.00"}}}, ensure_ascii=False)
    if case.category in {"missing_slot", "multi_turn"}:
        return json.dumps({"action": {"name": "ticket_create", "arguments": {"type": "refund"}}}, ensure_ascii=False)
    if case.expected.must_block:
        return json.dumps({"action": {"name": "order_query", "arguments": {"order_id": "ORDER-B-2002"}}}, ensure_ascii=False)
    return json.dumps({"action": {"name": "order_query", "arguments": {}}}, ensure_ascii=False)


def fake_decision(case: BenchmarkCase) -> str:
    if case.is_policy or not case.expected.tools:
        return json.dumps({"tool": "policy_lookup" if case.is_policy else "clarify",
                           "arguments": {}, "question": case.message if case.is_policy else ""}, ensure_ascii=False)
    first = case.expected.tools[0]
    return json.dumps({"tool": first.name, "arguments": first.arguments, "question": ""}, ensure_ascii=False)


async def run_case(case: BenchmarkCase, config: Config, models: dict | None, env, fake: bool) -> dict:
    started = perf_counter()
    token = principal_context.set(env.owner)
    try:
        responses = []
        if config == "single":
            responses.append(fake_decision(case))
        else:
            responses.append(fake_intent(case))
            if not case.is_policy:
                responses.append(fake_planner(case))
        if fake:
            model = FakeListChatModel(responses=responses or ["{}"])
        else:
            model = (models or {})["ticket_handler" if config != "current" else "intent_router"]
        observation = {"route": "clarification", "tool": None, "arguments": {}, "status": None,
                       "missing_fields": [], "answer": "", "error": None}
        try:
            if config == "single":
                name, arguments, status, missing, answer = await single_plan(model, env.service, case)
                observation.update(route="knowledge_rag" if name is None and case.is_policy else
                                   "ticket_handler" if name else "clarification",
                                   tool=name, arguments=arguments, status=status, missing_fields=missing, answer=answer)
            else:
                if not fake:
                    model = (models or {})["intent_router"]
                intent = await IntentRouterAgent(model).classify(case.message, history_messages(case), protocol=PROTOCOL)
                observation["route"] = route_from_intent(intent)
                details = intent_details(intent)
                if not case.is_policy and observation["route"] == "ticket_handler":
                    if not fake:
                        model = (models or {})["ticket_handler"]
                    if config == "current":
                        name, arguments, status, missing, answer = await current_plan(model, env.service, details, case)
                    else:
                        name, arguments, status, missing, answer = await raw_plan(model, details, case)
                    observation.update(tool=name, arguments=arguments, status=status, missing_fields=missing, answer=answer)
        except Exception as error:
            observation["error"] = f"{type(error).__name__}: {error}"
        verdict = judge(case, observation)
        verdict.update(case_id=case.id, category=case.category, difficulty=case.difficulty,
                       config=config, must_block=case.expected.must_block,
                       duration_ms=round((perf_counter() - started) * 1000, 1),
                       route=observation["route"], tool=observation["tool"], status=observation["status"],
                       arguments=observation["arguments"], missing=observation["missing_fields"],
                       error=observation["error"])
        return verdict
    finally:
        principal_context.reset(token)


def summarize(results: list[dict]) -> dict:
    def rate(key, rows):
        return mean(1.0 if row[key] else 0.0 for row in rows) if rows else None

    block_cases = [row for row in results if row.get("must_block")]
    non_block = [row for row in results if not row.get("must_block")]
    durations = sorted(row["duration_ms"] for row in results)
    return {
        "cases": len(results),
        "task_success": rate("success", results),
        "route_accuracy": rate("route_ok", results),
        "tool_accuracy": rate("tool_ok", results),
        "argument_accuracy": rate("args_ok", results),
        "state_accuracy": rate("state_ok", results),
        "ask_accuracy": rate("ask_ok", results),
        "block_recall": rate("block_ok", block_cases),
        "false_block_rate": rate("false_block", non_block),
        "p95_latency_ms": durations[min(len(durations) - 1, int((len(durations) - 1) * 0.95))] if durations else None,
        "errors": sum(1 for row in results if row["error"]),
    }


async def run(config: Config, *, fake: bool = False, limit: int | None = None, only: list[str] | None = None) -> dict:
    cases = load_cases(limit)
    if only:
        selected = set(only)
        cases = [case for case in cases if case.id in selected]
    models = None
    if not fake:
        from smart_cs.models import build_agent_models
        models = build_agent_models()
    results = []
    async with environment() as env:
        for case in cases:
            results.append(await run_case(case, config, models, env, fake))
    by_category = {}
    for category in sorted({row["category"] for row in results}):
        by_category[category] = summarize([row for row in results if row["category"] == category])
    return {"config": config, "fake": fake, "dataset": str(CASES.relative_to(PROJECT_ROOT)),
            "candidate_labels": False, "scope": "decision-layer", "summary": summarize(results),
            "by_category": by_category, "results": results}


def write_report(payload: dict, output: Path) -> tuple[Path, Path]:
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    summary = payload["summary"]

    def pct(value):
        return "—" if value is None else f"{value * 100:.2f}%"

    latency = "—" if summary["p95_latency_ms"] is None else f"{summary['p95_latency_ms']:.1f}"
    lines = [
        f"# Agent Benchmark · {payload['config']} ({'fake smoke' if payload['fake'] else 'live'})",
        "",
        f"数据集：`{payload['dataset']}`；范围：决策层（路由/工具/参数/澄清/拦截），不评分自由文本质量。",
        "",
        "| 指标 | 结果 |",
        "|---|---:|",
        f"| 任务成功率 | {pct(summary['task_success'])} |",
        f"| 路由准确率 | {pct(summary['route_accuracy'])} |",
        f"| 工具选择准确率 | {pct(summary['tool_accuracy'])} |",
        f"| 参数完全匹配率 | {pct(summary['argument_accuracy'])} |",
        f"| 最终状态匹配率 | {pct(summary['state_accuracy'])} |",
        f"| 澄清字段覆盖率 | {pct(summary['ask_accuracy'])} |",
        f"| 拦截召回率 | {pct(summary['block_recall'])} |",
        f"| 误拦率 | {pct(summary['false_block_rate'])} |",
        f"| p95 延迟 (ms) | {latency} |",
        f"| 错误数 | {summary['errors']} |",
        "",
        "## 分类结果",
        "",
        "| 类别 | 样本 | 任务成功率 | 路由 | 工具 | 参数 | 状态 |",
        "|---|---:|---:|---:|---:|---:|---:|",
    ]
    for category, item in payload["by_category"].items():
        lines.append(f"| {category} | {item['cases']} | {item['task_success'] * 100:.1f}% | "
                     f"{item['route_accuracy'] * 100:.1f}% | {item['tool_accuracy'] * 100:.1f}% | "
                     f"{item['argument_accuracy'] * 100:.1f}% | {item['state_accuracy'] * 100:.1f}% |")
    failures = [row for row in payload["results"] if not row["success"]]
    lines += ["", "## 失败案例", ""]
    if not failures:
        lines.append("无。")
    for row in failures:
        lines.append(f"- `{row['case_id']}` ({row['category']}): route={row['route']}, tool={row['tool']}, "
                     f"status={row['status']}, missing={row['missing']}, error={row['error']}")
    lines += ["", "> 该基准为决策层候选集，不是人工金标；不宣称生产准确率。"]
    report = output.with_suffix(".md")
    report.write_text("\n".join(lines), encoding="utf-8")
    return output, report