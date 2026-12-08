"""Compare chunking strategies on the local frozen public corpus without publishing an index."""
import argparse
import asyncio
from collections import defaultdict
from hashlib import sha256
import json
import math
from pathlib import Path
import re
from statistics import mean
from time import perf_counter
import unicodedata

from dotenv import load_dotenv
import httpx
import numpy as np

from smart_cs.ingestion import preparation
from smart_cs.retrieval.clients import LocalModels
from smart_cs.retrieval.embedding import EmbeddingAdapter
from smart_cs.retrieval.reranking import CrossEncoderReranker, RerankConfig, validate_identity
from smart_cs.schemas.ingestion import IngestionOptions
from smart_cs.settings import ENV_PATH, PROJECT_ROOT
from evaluate_hybrid import write

CORPUS = PROJECT_ROOT / ".local/public-ingestion-v3-final"
PROBES = PROJECT_ROOT / "tests/fixtures/chunking_public_probes.json"
OUTPUT = PROJECT_ROOT / ".local/chunking"
PROFILES = {
    "A-structural": {"max_chars": 1000, "overlap_chars": 100},
    "B-article": {"chunker": "article-merge", "max_chars": 360, "overlap_chars": 0},
    "C-bge": {"chunker": "bge-semantic", "max_tokens": 360, "min_tokens": 100, "semantic_threshold": 0.65},
}
K = 5
CANDIDATES = 20


class ProbeModels(LocalModels):
    """Batch tokenizer calls while preserving the existing BGE split algorithm."""
    def prime_tokens(self, texts):
        unique = list(dict.fromkeys(texts))
        self.tokens = {}
        for start in range(0, len(unique), 128):
            batch = unique[start:start + 128]
            self.tokens.update(zip(batch, super().tokenize(batch, max_tokens=320, overlap=0), strict=True))

    def tokenize(self, texts, max_tokens=300, overlap=0):
        if (max_tokens, overlap) == (320, 0):
            return [self.tokens[text] for text in texts]
        return super().tokenize(texts, max_tokens=max_tokens, overlap=overlap)


def normalized(text):
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", text))


def digest(data):
    return sha256(json.dumps(data, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()


def corpus_sources():
    manifest = json.loads((CORPUS / "manifest.json").read_text("utf-8"))
    entries = manifest if isinstance(manifest, list) else manifest["documents"]
    sources = []
    for item in entries:
        path = (CORPUS / item["file"]).resolve()
        meta = item["metadata"]
        if not path.is_relative_to(CORPUS.resolve()) or meta["access_scope"] != "public":
            raise ValueError("Expected a local public source")
        artifact = sha256(path.read_bytes()).hexdigest()
        if artifact != meta["expected_sha256"] or meta["effective_from"] > "2026-12-04":
            raise ValueError("Source hash or evaluation date does not match the public release")
        sources.append((path, meta, artifact))
    return sources


def validate_probes(probes, chunks):
    combined = defaultdict(str)
    for chunk in chunks:
        combined[chunk["source"], chunk["heading"].split(" / ")[-1]] += normalized(chunk["content"])
    if len({case["id"] for case in probes}) != len(probes):
        raise ValueError("Duplicate probe ID")
    for case in probes:
        body = combined[case["source"], case["article"]]
        missing = [span for span in case["spans"] if normalized(span) not in body]
        if missing:
            raise ValueError(f"Unbound evidence in {case['id']}: {len(missing)} span(s)")


def chunks_for(arm, sources, models):
    options = IngestionOptions(**PROFILES[arm])
    result = []
    for source, meta, artifact in sources:
        prepared = preparation.prepare_document(source, options, models if arm == "C-bge" else None)
        chunks = prepared["chunks"]
        for index, chunk in enumerate(chunks):
            result.append({**chunk, "id": f"{source.stem}:{index:04}", "source": source.stem,
                           "title": meta["title"], "version": meta["version"], "asset_sha256": artifact})
    return result


def score(case, ranked):
    required = [normalized(span) for span in case["spans"]]
    first_rank = None
    covered = set()
    for rank, row in enumerate(ranked, 1):
        if row["source"] != case["source"] or row["heading"].split(" / ")[-1] != case["article"]:
            continue
        text = normalized(row["content"])
        hits = {i for i, span in enumerate(required) if span in text}
        covered.update(hits)
        if hits and first_rank is None:
            first_rank = rank
    return {"matched": sorted(covered), "required": len(required), "complete": len(covered) == len(required),
            "recall": len(covered) / len(required), "mrr": 1 / first_rank if first_rank else 0,
            "ranked_ids": [row["id"] for row in ranked],
            "context_chars": sum(len(row["content"]) for row in ranked)}


def percentile(values, q):
    return sorted(values)[math.ceil(len(values) * q) - 1]


def summarize(rows, metric):
    available = [item for row in rows if (item := row.get(metric)) is not None]
    return {"assigned": len(rows), "scored": len(available),
            "complete": sum(result["complete"] for result in available),
            "recall": mean(result["recall"] for result in available) if available else None,
            "mrr": mean(result["mrr"] for result in available) if available else None,
            "mean_context_chars": round(mean(result["context_chars"] for result in available), 1) if available else None}


async def evaluate(root):
    models = ProbeModels()
    adapter = EmbeddingAdapter(models)
    identity = adapter.identity()
    deployed = RerankConfig.deployed()
    async with httpx.AsyncClient(trust_env=False, timeout=8) as client:
        response = await client.get(models.reranker_url + "/identity")
        response.raise_for_status()
        reranker_identity = validate_identity(response.json())
    config = deployed.model_copy(update={"expected_identity": reranker_identity["sha256"]})
    reranker = CrossEncoderReranker(config, url=models.reranker_url)
    sources = corpus_sources()
    probes = json.loads(PROBES.read_text("utf-8"))
    baseline = chunks_for("A-structural", sources, models)
    validate_probes(probes, baseline)
    write(root / "manifest.json", {
        "purpose": "paired diagnostic, author-labeled public evidence; fixed configs; no product index writes",
        "profiles": PROFILES, "source_hashes": {path.name: sha for path, _, sha in sources},
        "comparison_date": "2026-12-04", "labels_sha256": sha256(PROBES.read_bytes()).hexdigest(),
        "embedding": identity, "reranker": config.model_dump(), "reranker_profile_matches_deployed": config == deployed,
        "ranking": "local in-memory exact cosine; rerank dense top 20 and threshold before top 5",
        "known_cases": len(probes), "candidate_k": CANDIDATES, "top_k": K,
        "code_sha256": sha256(Path(__file__).read_bytes()).hexdigest(),
    })
    alternatives = []
    for max_chars, overlap in [(650, 100), (650, 150)]:
        options = IngestionOptions(max_chars=max_chars, overlap_chars=overlap)
        matches = all(
            [row["content_hash"] for row in preparation.prepare_document(path, options)["chunks"]]
            == [row["content_hash"] for row in baseline if row["source"] == path.stem]
            for path, _, _ in sources
        )
        alternatives.append({"max_chars": max_chars, "overlap": overlap, "identical_to_A": matches})
    write(root / "equivalent-profiles.json", alternatives)

    queries = await adapter.documents([case["question"] for case in probes], identity)
    query_vectors = np.asarray(queries, dtype=np.float32)
    vectors_by_text = {}
    rerank_cache = {}
    summaries = {}
    for arm in PROFILES:
        started = perf_counter()
        if arm == "C-bge":
            raw = [block for path, _, _ in sources for block in preparation.parse(path)]
            token_inputs = []
            for block in raw:
                lines = preparation.normalize(block.text).splitlines()
                if lines and block.kind == "table" and len(lines) > 1:
                    token_inputs.extend(lines[0] + "\n" + row for row in lines[1:])
                elif lines:
                    token_inputs.append("\n".join(lines))
            models.prime_tokens(token_inputs)
        chunks = baseline if arm == "A-structural" else chunks_for(arm, sources, models)
        texts = [f"{row['title']}\n{row['heading']}\n{row['content']}" for row in chunks]
        new_texts = list(dict.fromkeys(text for text in texts if text not in vectors_by_text))
        vectors_by_text.update(zip(new_texts, await adapter.documents(new_texts, identity), strict=True))
        dense = np.asarray([vectors_by_text[text] for text in texts], dtype=np.float32)
        build_ms = round((perf_counter() - started) * 1000, 1)
        sizes = [len(row["content"]) for row in chunks]
        print(f"{arm} indexed {len(chunks)} chunks", flush=True)
        rows = []
        for case, query in zip(probes, query_vectors, strict=True):
            started = perf_counter()
            similarities = dense @ query
            order = sorted(range(len(chunks)), key=lambda i: (-float(similarities[i]), chunks[i]["id"]))[:CANDIDATES]
            candidates = [chunks[index] for index in order]
            query_ms = round((perf_counter() - started) * 1000, 3)
            record = {"case": case["id"], "source": case["source"], "split": case["split"],
                      "dense_at_5": score(case, candidates[:K]), "dense_at_20": score(case, candidates),
                      "dense_ms_excluding_embedding": query_ms,
                      "unavailable_spans": [n for n, span in enumerate(case["spans"])
                          if not any(row["source"] == case["source"]
                              and row["heading"].split(" / ")[-1] == case["article"]
                              and normalized(span) in normalized(row["content"]) for row in chunks)]}
            passages = [f"{row['heading']}\n{row['content']}" for row in candidates]
            cache_key = (case["question"], tuple(passages))
            result = rerank_cache.get(cache_key)
            started = perf_counter()
            if result is None:
                result = await reranker.score(case["question"], passages)
                rerank_cache[cache_key] = result
            ranking = sorted(zip(result["scores"], candidates, strict=True), key=lambda item: (-item[0], item[1]["id"]))
            filtered = [row for value, row in ranking if value >= config.min_score]
            record.update(rerank_at_5=score(case, filtered[:K]), rerank_server_ms=result["duration_ms"],
                          rerank_elapsed_ms=round((perf_counter() - started)*1000, 3),
                          truncated_pairs=result["truncated_pairs"])
            rows.append(record)
            write(root / f"{arm}-rows.json", rows)
        report = {
            "chunks": len(chunks), "total_chars": sum(sizes), "chars_p50": percentile(sizes, .50),
            "chars_p95": percentile(sizes, .95), "chars_max": max(sizes),
            "build_ms": build_ms, "build_ms_shared_embedding_cache": True,
            "rerank_server_ms_p95": percentile([row["rerank_server_ms"] for row in rows], .95),
            "truncated_pairs": sum(row["truncated_pairs"] for row in rows),
            "unavailable_spans": sum(len(row["unavailable_spans"]) for row in rows),
            "metrics": {partition: {metric: summarize([row for row in rows if partition == "all"
                or row["split"] == partition], metric)
                for metric in ("dense_at_5", "dense_at_20", "rerank_at_5")}
                for partition in ("all", "development", "comparison")},
        }
        write(root / f"{arm}-chunks.json", chunks)
        summaries[arm] = report
        write(root / "summary.json", summaries)
        print(f"{arm} scored {len(rows)} queries", flush=True)
    if adapter.identity() != identity:
        raise ValueError("Embedding identity changed during evaluation")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", required=True)
    args = parser.parse_args()
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,63}", args.run):
        parser.error("Invalid local run identifier")
    root = OUTPUT / args.run
    root.mkdir(parents=True, exist_ok=False)
    load_dotenv(ENV_PATH)
    asyncio.run(evaluate(root))


if __name__ == "__main__":
    main()

