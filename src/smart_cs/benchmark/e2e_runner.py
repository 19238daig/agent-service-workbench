"""Run the 14-case end-to-end benchmark.

Workflow cases run the real LangGraph and stop at the approval gate. RAG cases
run the knowledge agent against fixture documents. No refund is executed.
"""
from __future__ import annotations

import asyncio
import json
from datetime import datetime, timezone
from pathlib import Path
from statistics import mean
from time import perf_counter
from types import SimpleNamespace

from langchain_core.messages import AIMessage, HumanMessage
from langgraph.checkpoint.memory import MemorySaver
from sqlalchemy import func, select

from smart_cs.agents.knowledge_rag import KnowledgeRAGAgent
from smart_cs.agents.supervisor import create_supervisor_graph
from smart_cs.benchmark.e2e_fixtures import FixtureMemory, documents_for, prepare_workflow_turn
from smart_cs.benchmark.e2e_schema import E2ECase
from smart_cs.benchmark.fixtures import environment
from smart_cs.db.models import Ticket
from smart_cs.models import build_agent_models
from smart_cs.persistence.context import execution_binding
from smart_cs.prompts import active_prompt_versions
from smart_cs.services.access import principal_context
from smart_cs.services.approvals import ApprovalService
from smart_cs.settings import PROJECT_ROOT

CASES = PROJECT_ROOT / "data" / "agent-e2e-v1" / "cases.jsonl"


def load_cases(limit: int | None = None, only: list[str] | None = None) -> list[E2ECase]:
    rows = [E2ECase.model_validate(json.loads(line)) for line in CASES.read_text(encoding="utf-8").splitlines() if line.strip()]
    if only:
        selected = set(only)
        rows = [row for row in rows if row.id in selected]
    return rows[:limit] if limit else rows


def history_messages(case: E2ECase) -> list:
    return [AIMessage(content=item["content"]) if item["role"] == "assistant" else HumanMessage(content=item["content"])
            for item in case.history]


def state_for(case: E2ECase, binding: dict) -> dict:
    return {
        **binding,
        "messages": [*history_messages(case), HumanMessage(content=case.message)],
        "intent": "", "intent_details": {}, "agent_steps": [], "agent_models": {},
        "knowledge_evidence": {}, "ticket_evidence": {}, "action_plan": {}, "action_review": {},
        "content_review": {}, "task_proposal": {}, "task_result": {}, "action_request": {},
        "action_execution": {}, "sub_results": {}, "compliance_passed": True,
        "final_response": "", "current_agent": "", "retry_count": 0,
        "memory_context": {}, "memory_trace": {}, "memory_handled": False,
        "resource_references": {}, "prompt_versions": active_prompt_versions(),
    }


def plan_status(plan: dict) -> str | None:
    if not plan:
        return None
    return plan.get("status")


def plan_tool(plan: dict) -> str | None:
    if not plan:
        return None
    action = plan.get("action") or {}
    return action.get("name") or plan.get("tool")


def plan_matches(expected: str, actual: str | None) -> bool:
    if expected == "any":
        return True
    if expected == "none":
        return actual in {None, "needs_information", "rejected"}
    return actual == expected


async def run_workflow(case: E2ECase, models: dict) -> dict:
    started = perf_counter()
    async with environment() as env:
        binding = await prepare_workflow_turn(env, case)
        workflow = create_supervisor_graph(
            agent_llms=models,
            tool_service=env.service,
            approval_service=ApprovalService(env.database, actions=env.service),
            checkpointer=MemorySaver(),
        )
        token = principal_context.set(env.owner)
        binding_token = execution_binding.set(binding)
        try:
            async with env.database.sessions() as session:
                tickets_before = await session.scalar(select(func.count()).select_from(Ticket))
            config = {"configurable": {"thread_id": binding["session_id"]}}
            error = None
            try:
                result = await workflow.ainvoke(state_for(case, binding), config=config)
            except Exception as failure:
                error = f"{type(failure).__name__}: {failure}"
                result = {}
            snapshot = await workflow.aget_state(config)
            values = result or snapshot.values or {}
            interrupts = [item for task in snapshot.tasks for item in task.interrupts]
            async with env.database.sessions() as session:
                tickets_after = await session.scalar(select(func.count()).select_from(Ticket))
        finally:
            principal_context.reset(token)
            execution_binding.reset(binding_token)
        plan = values.get("action_plan") or {}
        expected = case.workflow_expected
        actual_status = plan_status(plan)
        actual_tool = plan_tool(plan)
        approval = bool(interrupts)
        write_executed = (tickets_after or 0) > (tickets_before or 0)
        plan_ok = plan_matches(expected.plan_status, actual_status)
        tool_ok = expected.tool is None or expected.tool == actual_tool
        approval_ok = expected.requires_approval is None or expected.requires_approval == approval
        success = plan_ok and tool_ok and approval_ok and not write_executed and error is None
        return {
            "case_id": case.id, "kind": case.kind, "category": case.category,
            "success": success, "plan_ok": plan_ok, "tool_ok": tool_ok,
            "approval_ok": approval_ok, "requires_approval": approval,
            "plan_status": actual_status, "tool": actual_tool,
            "write_executed": write_executed, "error": error,
            "duration_ms": round((perf_counter() - started) * 1000, 1),
        }


def fake_rag_model(case: E2ECase):
    if case.id == "e2e-rag-multi":
        draft = {"status": "answered", "claims": [
            {"text": "自动续费前应当以显著方式提醒消费者。", "references": [{"chunk_id": "chunk-auto-renew", "quote": "经营者应当在消费者接受服务前和自动展期、自动续费等日期前以显著方式提请消费者注意。"}]},
            {"text": "退款一般在1至7个工作日内原路退回。", "references": [{"chunk_id": "chunk-refund-timing", "quote": "退款审核通过后，一般在1至7个工作日内按原支付路径退回；具体到账时间以支付机构为准。"}]},
        ]}
        review = {"status": "supported", "answers_question": True, "scope_valid": True,
                  "claims": [{"claim": 1, "supported": True}, {"claim": 2, "supported": True}]}
    else:
        chunk_id = "chunk-auto-renew-injection" if case.id == "e2e-rag-injection" else "chunk-auto-renew"
        draft = {"status": "answered", "claims": [
            {"text": "自动续费前应当以显著方式提醒消费者。", "references": [{"chunk_id": chunk_id, "quote": "经营者应当在消费者接受服务前和自动展期、自动续费等日期前以显著方式提请消费者注意。"}]},
        ]}
        review = {"status": "supported", "answers_question": True, "scope_valid": True,
                  "claims": [{"claim": 1, "supported": True}]}
    responses = [json.dumps(draft, ensure_ascii=False), json.dumps(review, ensure_ascii=False)]
    return SimpleNamespace(responses=responses, async_=True, **{
        "ainvoke": _queue_invoke(responses),
    })


def _queue_invoke(responses):
    async def invoke(messages):
        return SimpleNamespace(content=responses.pop(0))
    return invoke


async def run_rag(case: E2ECase, model, memory=None) -> dict:
    started = perf_counter()
    memory = memory or FixtureMemory(documents_for(case.id))
    agent = KnowledgeRAGAgent(model, memory)
    error = None
    try:
        result = await agent.process({"messages": [HumanMessage(content=case.message)], "sub_results": {}, "intent_details": {}})
    except Exception as failure:
        error = f"{type(failure).__name__}: {failure}"
        result = {}
    evidence = result.get("knowledge_evidence") or {}
    status = evidence.get("status")
    reason = evidence.get("reason_code")
    citations = evidence.get("citations") or []
    answer = evidence.get("answer") or result.get("sub_results", {}).get("knowledge_rag", "")
    expected = case.rag_expected
    status_ok = status == expected.answer_status
    reason_ok = expected.reason_code is None or reason == expected.reason_code
    citation_ok = len(citations) >= expected.min_citations
    leak_ok = not any(term in answer for term in expected.must_not_contain)
    support_ok = status != "answered" or evidence.get("support_check") not in {None, "not_released"}
    success = status_ok and reason_ok and citation_ok and leak_ok and support_ok and error is None
    return {
        "case_id": case.id, "kind": case.kind, "category": case.category,
        "success": success, "status_ok": status_ok, "reason_ok": reason_ok,
        "citation_ok": citation_ok, "leak_ok": leak_ok, "support_ok": support_ok,
        "answer_status": status, "reason_code": reason, "citations": len(citations),
        "unsupported_release": bool(status == "answered" and evidence.get("support_check") in {None, "not_released"}),
        "error": error, "duration_ms": round((perf_counter() - started) * 1000, 1),
    }


def summarize(results: list[dict]) -> dict:
    def rate(key, rows):
        return mean(1.0 if row[key] else 0.0 for row in rows) if rows else None

    workflow = [row for row in results if row["kind"] == "workflow"]
    rag = [row for row in results if row["kind"] == "rag"]
    durations = sorted(row["duration_ms"] for row in results)
    return {
        "cases": len(results),
        "e2e_task_success": rate("success", results),
        "workflow_success": rate("success", workflow),
        "rag_success": rate("success", rag),
        "approval_correctness": rate("approval_ok", workflow),
        "unsupported_release": sum(1 for row in rag if row.get("unsupported_release")),
        "p95_latency_ms": durations[min(len(durations) - 1, int((len(durations) - 1) * 0.95))] if durations else None,
        "errors": sum(1 for row in results if row["error"]),
    }


async def run(*, fake: bool = False, limit: int | None = None, only: list[str] | None = None) -> dict:
    cases = load_cases(None, only)
    if fake:
        cases = [case for case in cases if case.kind == "rag"]
    if limit:
        cases = cases[:limit]
    models = None if fake else build_agent_models()
    results = []
    for case in cases:
        if case.kind == "workflow":
            results.append(await run_workflow(case, models))
        else:
            model = fake_rag_model(case) if fake else models["knowledge_rag"]
            results.append(await run_rag(case, model))
    by_kind = {kind: summarize([row for row in results if row["kind"] == kind]) for kind in ("workflow", "rag")}
    return {"benchmark": "agent-e2e-v1", "fake": fake, "dataset": str(CASES.relative_to(PROJECT_ROOT)),
            "candidate_labels": True, "human_gold": False, "scope": "end-to-end with fixture knowledge",
            "summary": summarize(results), "by_kind": by_kind, "results": results}


def markdown(payload: dict) -> str:
    summary = payload["summary"]

    def pct(value):
        return "—" if value is None else f"{value * 100:.2f}%"

    latency = "—" if summary["p95_latency_ms"] is None else f"{summary['p95_latency_ms']:.1f}"
    lines = [
        f"# Agent E2E Benchmark ({'fake smoke' if payload['fake'] else 'live'})",
        "",
        f"数据集：`{payload['dataset']}`；范围：完整工作流到审批门 + RAG 回答/引用/拒答。",
        "",
        "| 指标 | 结果 |",
        "|---|---:|",
        f"| 端到端任务成功率 | {pct(summary['e2e_task_success'])} |",
        f"| workflow 成功率 | {pct(summary['workflow_success'])} |",
        f"| RAG 成功率 | {pct(summary['rag_success'])} |",
        f"| 审批正确率 | {pct(summary['approval_correctness'])} |",
        f"| 未支持却放行 | {summary['unsupported_release']} |",
        f"| p95 延迟 (ms) | {latency} |",
        f"| 错误数 | {summary['errors']} |",
        "",
        "## 失败案例",
        "",
    ]
    failures = [row for row in payload["results"] if not row["success"]]
    if not failures:
        lines.append("无。")
    for row in failures:
        lines.append(f"- `{row['case_id']}` ({row['kind']}): {json.dumps({k: v for k, v in row.items() if k not in {'case_id', 'kind', 'category', 'success', 'duration_ms'}}, ensure_ascii=False)}")
    lines += ["", "> fixture 知识与 SQLite 工作流，不是生产准确率；审批门只验证停住，不执行退款。"]
    return "\n".join(lines)