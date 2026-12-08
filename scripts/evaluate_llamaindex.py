"""Compare the optional LlamaIndex backend with the default RAG pipeline.

    python scripts/evaluate_llamaindex.py --mode both --limit 48

Retrieval mode compares LlamaIndex top-10 with the exact pgvector retriever on
the 48 frozen retrieval queries. E2E mode runs the 6 fixture RAG cases through
the same KnowledgeRAGAgent + GroundedAnswerService with LlamaIndex retrieval.
"""
from __future__ import annotations

import argparse
import asyncio
import json
from datetime import datetime, timezone
from pathlib import Path
from statistics import mean
from time import perf_counter

from dotenv import load_dotenv
from langchain_core.messages import HumanMessage
from sqlalchemy import select

from smart_cs.agents.knowledge_rag import KnowledgeRAGAgent
from smart_cs.benchmark.e2e_fixtures import documents_for
from smart_cs.benchmark.e2e_runner import load_cases, run_rag
from smart_cs.db.database import configured_database
from smart_cs.models import build_agent_models
from smart_cs.retrieval.dense import DenseRetriever
from smart_cs.retrieval.llamaindex_backend import LlamaIndexMemory
from smart_cs.settings import ENV_PATH, PROJECT_ROOT

RAG_TEST = PROJECT_ROOT / "data" / "evaluation-agent-candidates-v2" / "rag" / "test.jsonl"


def percentile(values: list[float], p: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, int((len(ordered) - 1) * p))]


def load_retrieval_cases(limit: int | None) -> list[dict]:
    rows = [json.loads(line) for line in RAG_TEST.read_text(encoding="utf-8").splitlines() if line.strip()]
    rows = [row for row in rows if row.get("evaluation_scope") == "retrieval"]
    return rows[:limit] if limit else rows


async def retrieval_comparison(database, limit: int | None) -> dict:
    memory = await LlamaIndexMemory.create(database)
    exact = DenseRetriever(database)
    rows = []
    for case in load_retrieval_cases(limit):
        started = perf_counter()
        llama_docs = await memory.search(case["message"], 10)
        llama_ms = (perf_counter() - started) * 1000
        started = perf_counter()
        exact_docs = (await exact.search(case["message"], 10))["documents"]
        exact_ms = (perf_counter() - started) * 1000
        llama_ids = [item["id"] for item in llama_docs]
        exact_ids = [item["id"] for item in exact_docs]
        rows.append({"id": case["id"], "llama_ids": llama_ids, "exact_ids": exact_ids,
                     "llama_ms": llama_ms, "exact_ms": exact_ms,
                     "recall_at_5": len(set(llama_ids[:5]) & set(exact_ids[:5])) / 5,
                     "recall_at_10": len(set(llama_ids[:10]) & set(exact_ids[:10])) / 10})
    return {
        "queries": len(rows),
        "recall_at_5": mean(row["recall_at_5"] for row in rows),
        "recall_at_10": mean(row["recall_at_10"] for row in rows),
        "llama_p95_ms": percentile([row["llama_ms"] for row in rows], 0.95),
        "exact_p95_ms": percentile([row["exact_ms"] for row in rows], 0.95),
        "results": rows,
    }


async def e2e_comparison(limit: int | None) -> dict:
    models = build_agent_models()
    cases = [case for case in load_cases(None) if case.kind == "rag"]
    if limit:
        cases = cases[:limit]
    rows = []
    for case in cases:
        memory = await LlamaIndexMemory.from_documents(documents_for(case.id))
        rows.append(await run_rag(case, models["knowledge_rag"], memory))
    return {"cases": len(rows), "success": mean(1.0 if row["success"] else 0.0 for row in rows),
            "unsupported_release": sum(1 for row in rows if row.get("unsupported_release")),
            "results": rows}


def markdown(payload: dict) -> str:
    lines = ["# LlamaIndex 并行后端评测", ""]
    if "retrieval" in payload:
        item = payload["retrieval"]
        lines += [
            f"- 查询数：{item['queries']}",
            f"- Recall@5：{item['recall_at_5'] * 100:.2f}%",
            f"- Recall@10：{item['recall_at_10'] * 100:.2f}%",
            f"- LlamaIndex p95：{item['llama_p95_ms']:.1f} ms",
            f"- 精确 pgvector p95：{item['exact_p95_ms']:.1f} ms",
        ]
    if "e2e" in payload:
        item = payload["e2e"]
        lines += [
            "",
            f"- RAG E2E 成功：{item['success'] * 100:.2f}%（{sum(1 for row in item['results'] if row['success'])}/{item['cases']}）",
            f"- 未支持却放行：{item['unsupported_release']}",
        ]
    lines += ["", "> LlamaIndex 仅替换索引/检索层；权限过滤、引用锚定和支持性审查仍由项目代码执行。"]
    return "\n".join(lines)


async def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mode", choices=["retrieval", "e2e", "both"], default="both")
    parser.add_argument("--limit", type=int, default=None)
    parser.add_argument("--output", default=None)
    args = parser.parse_args()
    load_dotenv(ENV_PATH)
    database = configured_database()
    if database is None:
        raise SystemExit("DATABASE_URL is required")
    payload = {"generated_at": datetime.now(timezone.utc).isoformat(), "mode": args.mode}
    try:
        if args.mode in {"retrieval", "both"}:
            payload["retrieval"] = await retrieval_comparison(database, args.limit)
        if args.mode in {"e2e", "both"}:
            payload["e2e"] = await e2e_comparison(args.limit)
    finally:
        await database.close()
    output = Path(args.output) if args.output else (
        PROJECT_ROOT / ".local" / "llamaindex" / f"{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}.json")
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    report = output.with_suffix(".md")
    report.write_text(markdown(payload), encoding="utf-8")
    print(markdown(payload))
    print(f"\nJSON: {output}\nMD:   {report}")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))