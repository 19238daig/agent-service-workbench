"""Run one real chat turn and export its full trace to Phoenix.

    docker compose -f docker-compose.observability.yml up -d
    OTEL_EXPORTER_OTLP_ENDPOINT=http://127.0.0.1:4317 python scripts/demo_full_trace.py

The run uses a throwaway SQLite fixture and a real model gateway. It stops at the
approval gate; no refund is executed.
"""
from __future__ import annotations

import asyncio
import os

from dotenv import load_dotenv
from langchain_core.messages import HumanMessage
from langgraph.checkpoint.memory import MemorySaver
from opentelemetry import trace

from smart_cs.agents.supervisor import create_supervisor_graph
from smart_cs.benchmark.fixtures import OWN_ORDER, environment
from smart_cs.db.models import ChatMessage, ChatSession, ChatTurn, ExecutionRun
from smart_cs.models import build_agent_models
from smart_cs.persistence.context import execution_binding
from smart_cs.prompts import active_prompt_versions
from smart_cs.schemas.tasks import PROTOCOL
from smart_cs.services.access import principal_context
from smart_cs.services.approvals import ApprovalService
from smart_cs.settings import ENV_PATH
from smart_cs.tracing.otel_config import init_tracer

MESSAGE = f"请为订单 {OWN_ORDER} 创建退款工单草稿：退款 100 元，原因尺寸不合适。"


async def main() -> int:
    load_dotenv(ENV_PATH)
    endpoint = os.getenv("OTEL_EXPORTER_OTLP_ENDPOINT", "http://127.0.0.1:4317").strip()
    init_tracer(otlp_endpoint=endpoint or None)
    tracer = trace.get_tracer("smart-cs-demo")
    async with environment() as env:
        async with env.database.sessions.begin() as session:
            session.add(ChatSession(id="trace-demo", user_id=env.owner.subject_id, title="Trace demo",
                                    thread_id="trace-demo-thread", active_run_id="trace-demo-run"))
            session.add(ExecutionRun(id="trace-demo-run", request_id="trace-demo-request", trace_id="0" * 32,
                                     session_id="trace-demo", subject_id=env.owner.subject_id,
                                     status="running", snapshot={}))
            await session.flush()
            session.add(ChatMessage(id="trace-demo-user-message", session_id="trace-demo",
                                    user_id=env.owner.subject_id, sequence=1, role="user",
                                    content=MESSAGE, run_id="trace-demo-run"))
            await session.flush()
            session.add(ChatTurn(id="trace-demo-turn", session_id="trace-demo", user_id=env.owner.subject_id,
                                 current_run_id="trace-demo-run", user_message_id="trace-demo-user-message",
                                 graph_version="four-agents-v1", authorization_role="customer",
                                 context_fingerprint="0" * 64, model_fingerprint="0" * 64, status="running"))
        models = build_agent_models()
        workflow = create_supervisor_graph(
            agent_llms=models,
            tool_service=env.service,
            approval_service=ApprovalService(env.database, actions=env.service),
            checkpointer=MemorySaver(),
        )
        identity = env.owner
        binding = {
            "identity_context": identity.model_dump(exclude={"auth_session_id"}),
            "user_id": identity.subject_id, "session_id": "trace-demo",
            "run_id": "trace-demo-run", "request_id": "trace-demo-request",
            "trace_id": "", "turn_id": "trace-demo-turn", "task_protocol": PROTOCOL,
        }
        principal_token = principal_context.set(identity)
        binding_token = execution_binding.set(binding)
        state = {
            **binding, "messages": [HumanMessage(content=MESSAGE)],
            "intent": "", "intent_details": {}, "agent_steps": [], "agent_models": {},
            "knowledge_evidence": {}, "ticket_evidence": {}, "action_plan": {}, "action_review": {},
            "content_review": {}, "task_proposal": {}, "task_result": {}, "action_request": {},
            "action_execution": {}, "sub_results": {}, "compliance_passed": True,
            "final_response": "", "current_agent": "", "retry_count": 0,
            "memory_context": {}, "memory_trace": {}, "memory_handled": False,
            "resource_references": {}, "prompt_versions": active_prompt_versions(),
        }
        try:
            with tracer.start_as_current_span("demo_full_chat") as span:
                span.set_attribute("demo.message", MESSAGE)
                config = {"configurable": {"thread_id": "trace-demo"}}
                result = await workflow.ainvoke(state, config=config)
                context = span.get_span_context()
                trace_id = format(context.trace_id, "032x")
                span.set_attribute("demo.trace_id", trace_id)
                print(f"trace_id={trace_id}")
                print(f"intent={result.get('intent')}")
                print(f"steps={result.get('agent_steps')}")
                print(f"action_request={result.get('action_request', {}).get('status')}")
                print(f"action_plan={result.get('action_plan')}")
                print(f"action_review={result.get('action_review')}")
                print(f"compliance_passed={result.get('compliance_passed')}")
        finally:
            principal_context.reset(principal_token)
            execution_binding.reset(binding_token)
        provider = trace.get_tracer_provider()
        if hasattr(provider, "force_flush"):
            provider.force_flush(timeout_millis=10000)
        if hasattr(provider, "shutdown"):
            provider.shutdown()
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))