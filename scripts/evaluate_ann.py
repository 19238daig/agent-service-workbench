"""Compare exact pgvector cosine search with an HNSW index.

The experiment builds a TEMP table and index inside one connection, so the
production schema and default retrieval path are untouched.

Run:
    python scripts/evaluate_ann.py --limit 48 --ef 40,80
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
from sqlalchemy import select, text

from smart_cs.db.database import configured_database
from smart_cs.db.models import RetrievalIndex
from smart_cs.retrieval.embedding import EmbeddingAdapter
from smart_cs.settings import ENV_PATH, PROJECT_ROOT

RAG_TEST = PROJECT_ROOT / "data" / "evaluation-agent-candidates-v2" / "rag" / "test.jsonl"


def percentile(values: list[float], p: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, int((len(ordered) - 1) * p))]


def load_queries(limit: int | None) -> list[dict]:
    rows = [json.loads(line) for line in RAG_TEST.read_text(encoding="utf-8").splitlines() if line.strip()]
    rows = [row for row in rows if row.get("evaluation_scope") == "retrieval"]
    return rows[:limit] if limit else rows


async def run(limit: int | None, top_k: int, efs: list[int], query_source: str = "chunks") -> dict:
    database = configured_database()
    if database is None:
        raise SystemExit("DATABASE_URL is required")
    queries = load_queries(limit)
    adapter = EmbeddingAdapter()
    results = []
    try:
        async with database.sessions() as session:
            async with session.begin():
                index = await session.scalar(select(RetrievalIndex).where(RetrievalIndex.active.is_(True)))
                if index is None:
                    raise SystemExit("no active retrieval index")
                index_id = index.id
                expected = index.configuration["embedding_contract"]
                count = await session.scalar(text("SELECT count(*) FROM knowledge_embeddings WHERE index_id = :index_id"), {"index_id": index.id})
                if not count:
                    raise SystemExit("active index has no embeddings")
                await session.execute(text(
                    "CREATE TEMP TABLE bench_embeddings ON COMMIT PRESERVE ROWS AS "
                    "SELECT chunk_id AS id, embedding FROM knowledge_embeddings WHERE index_id = :index_id"
                ), {"index_id": index.id})
                started = perf_counter()
                await session.execute(text(
                    "CREATE INDEX bench_embeddings_hnsw ON bench_embeddings "
                    "USING hnsw (embedding vector_cosine_ops) WITH (m=16, ef_construction=64)"
                ))
                build_ms = (perf_counter() - started) * 1000
                index_bytes = await session.scalar(text("SELECT pg_relation_size('bench_embeddings_hnsw')"))
                if query_source == "chunks":
                    vectors = (await session.execute(text(
                        "SELECT embedding FROM bench_embeddings ORDER BY id LIMIT :n"
                    ), {"n": len(queries)})).scalars().all()
                    vectors = [json.loads(vector) if isinstance(vector, str) else list(vector) for vector in vectors]
                else:
                    vectors = [await adapter.query(case["message"], expected) for case in queries]
                for case, vector in zip(queries, vectors):
                    literal = "[" + ",".join(f"{float(value):.6f}" for value in vector) + "]"
                    await session.execute(text("SET LOCAL enable_indexscan = off"))
                    await session.execute(text("SET LOCAL enable_bitmapscan = off"))
                    exact_started = perf_counter()
                    exact = (await session.execute(text(
                        "SELECT id FROM bench_embeddings ORDER BY embedding <=> CAST(:vec AS vector) LIMIT :k"
                    ), {"vec": literal, "k": top_k})).scalars().all()
                    exact_ms = (perf_counter() - exact_started) * 1000
                    for ef in efs:
                        await session.execute(text("SET LOCAL enable_indexscan = on"))
                        await session.execute(text("SET LOCAL enable_bitmapscan = off"))
                        await session.execute(text(f"SET LOCAL hnsw.ef_search = {int(ef)}"))
                        ann_started = perf_counter()
                        ann = (await session.execute(text(
                            "SELECT id FROM bench_embeddings ORDER BY embedding <=> CAST(:vec AS vector) LIMIT :k"
                        ), {"vec": literal, "k": top_k})).scalars().all()
                        ann_ms = (perf_counter() - ann_started) * 1000
                        results.append({"id": case["id"], "ef": ef, "exact": exact, "ann": ann,
                                        "exact_ms": exact_ms, "ann_ms": ann_ms})
                await session.rollback()
    finally:
        await database.close()
    by_ef = {}
    for ef in efs:
        rows = [row for row in results if row["ef"] == ef]
        by_ef[str(ef)] = {
            "queries": len(rows),
            "recall_at_5": mean(len(set(row["ann"][:5]) & set(row["exact"][:5])) / 5 for row in rows),
            "recall_at_10": mean(len(set(row["ann"][:10]) & set(row["exact"][:10])) / 10 for row in rows),
            "exact_p50_ms": percentile([row["exact_ms"] for row in rows], 0.5),
            "exact_p95_ms": percentile([row["exact_ms"] for row in rows], 0.95),
            "ann_p50_ms": percentile([row["ann_ms"] for row in rows], 0.5),
            "ann_p95_ms": percentile([row["ann_ms"] for row in rows], 0.95),
        }
    return {"generated_at": datetime.now(timezone.utc).isoformat(), "index_id": index_id,
            "vectors": count, "top_k": top_k, "build_ms": round(build_ms, 3),
            "index_bytes": index_bytes, "query_source": query_source, "results": results, "by_ef": by_ef,
            "scope": "vector-only recall on a TEMP copy; production filters are not applied",
            "default_path_changed": False}


def markdown(payload: dict) -> str:
    lines = ["# 精确余弦 vs HNSW", "",
             f"- 向量数：{payload['vectors']}",
             f"- HNSW 构建：{payload['build_ms']:.1f} ms；索引大小：{payload['index_bytes'] / 1024 / 1024:.2f} MiB",
             f"- 查询数：{len({row['id'] for row in payload['results']})}；Top-K：{payload['top_k']}",
             "", "| ef_search | Recall@5 | Recall@10 | 精确 p95 (ms) | ANN p95 (ms) |", "|---:|---:|---:|---:|---:|"]
    for ef, item in payload["by_ef"].items():
        lines.append(f"| {ef} | {item['recall_at_5'] * 100:.2f}% | {item['recall_at_10'] * 100:.2f}% | "
                     f"{item['exact_p95_ms']:.3f} | {item['ann_p95_ms']:.3f} |")
    lines += ["", "> 只在 TEMP 表的向量列上比较 ANN 与精确排序，未应用文档权限/版本过滤；默认检索路径未改变。"]
    return "\n".join(lines)


async def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--limit", type=int, default=None)
    parser.add_argument("--top-k", type=int, default=10)
    parser.add_argument("--ef", default="40,80")
    parser.add_argument("--query-source", choices=["chunks", "bge"], default="chunks",
                        help="chunks = sample indexed vectors (no embedding service); bge = encode test questions")
    parser.add_argument("--output", default=None)
    args = parser.parse_args()
    load_dotenv(ENV_PATH)
    efs = [int(item) for item in args.ef.split(",") if item.strip()]
    payload = await run(args.limit, args.top_k, efs, args.query_source)
    output = Path(args.output) if args.output else (
        PROJECT_ROOT / ".local" / "ann" / f"{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}.json")
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    report = output.with_suffix(".md")
    report.write_text(markdown(payload), encoding="utf-8")
    print(markdown(payload))
    print(f"\nJSON: {output}\nMD:   {report}")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))