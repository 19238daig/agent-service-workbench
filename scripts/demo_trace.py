"""Emit a small trace to prove the OTel wiring.

Without an endpoint the script prints spans to the console:
    OTEL_CONSOLE_EXPORT=true python scripts/demo_trace.py

With Phoenix:
    docker compose -f docker-compose.observability.yml up -d
    OTEL_EXPORTER_OTLP_ENDPOINT=http://127.0.0.1:4317 python scripts/demo_trace.py
"""
from __future__ import annotations

import asyncio
import os

from smart_cs.tracing.otel_config import get_tracer, init_tracer, trace_agent_call


@trace_agent_call("demo_intent_router")
async def classify_demo(message: str) -> dict:
    await asyncio.sleep(0.01)
    return {"route": "knowledge_rag", "confidence": 0.93, "message": message}


@trace_agent_call("demo_knowledge_rag")
async def retrieve_demo() -> dict:
    await asyncio.sleep(0.02)
    return {"documents": 3, "citations": 2}


async def main() -> int:
    endpoint = os.getenv("OTEL_EXPORTER_OTLP_ENDPOINT", "").strip() or None
    if endpoint or os.getenv("OTEL_CONSOLE_EXPORT", "").lower() == "true":
        init_tracer(otlp_endpoint=endpoint)
    tracer = get_tracer()
    if tracer is None:
        print("OpenTelemetry SDK not installed; nothing to export.")
        return 1
    with tracer.start_as_current_span("demo_chat_turn") as span:
        span.set_attribute("demo.case", "policy_question")
        result = await classify_demo("退款多久到账？")
        docs = await retrieve_demo()
        span.set_attribute("demo.route", result["route"])
        span.set_attribute("demo.documents", docs["documents"])
        context = span.get_span_context()
        trace_id = format(context.trace_id, "032x")
        print(f"trace_id={trace_id}")
        print(f"route={result['route']} documents={docs['documents']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))