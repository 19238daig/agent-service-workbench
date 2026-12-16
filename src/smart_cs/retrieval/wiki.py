"""LLM Wiki online augmentation: off/shadow/augment with fail-open base results.

Only reviewed public aliases of active published revisions are matched. Every
candidate page is fully revalidated against the active index, current business
date, public document state and full input manifest before any evidence chunk
enters the candidate merge. Evidence chunks get real cosine scores from the
same query vector; no score is synthesized from topic relevance.
"""
from __future__ import annotations

import asyncio
import logging
import os
import re
from time import perf_counter
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select, text
from smart_cs.db.models import (
    KnowledgeChunk, KnowledgeDocument, KnowledgeEmbedding, KnowledgeIngestion,
    RetrievalIndex, RetrievalIndexDocument,
)
from smart_cs.observability.context import run_context
from smart_cs.performance.runtime import event
from smart_cs.repositories import wiki as wiki_repo
from smart_cs.retrieval.policy import COLLECTIONS, business_date, current_document_ids
from smart_cs.schemas.errors import ApplicationError
from smart_cs.schemas.wiki import GENERIC_TERMS, normalize_term
from smart_cs.services.wiki_inputs import validate_revision_dependencies

logger = logging.getLogger(__name__)

MAX_TOPICS_CEILING = 5
MAX_EXTRA_CEILING = 10
ABS_MAX_BUDGET = 4
MIN_TRIGGER_LENGTH = 3


class WikiConfig(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True, frozen=True)
    mode: Literal['off', 'shadow', 'augment'] = 'off'
    max_topics: int = Field(default=2, ge=1, le=MAX_TOPICS_CEILING)
    max_extra_chunks: int = Field(default=4, ge=0, le=MAX_EXTRA_CEILING)
    timeout_ms: int = Field(default=120, ge=10, le=5000)

    @classmethod
    def from_env(cls) -> 'WikiConfig':
        mode = os.getenv('RAG_WIKI_MODE', 'off').strip().lower()
        if mode not in {'off', 'shadow', 'augment'}:
            raise ApplicationError('WIKI_CONFIG_INVALID', 'RAG_WIKI_MODE必须为off、shadow或augment。', 503)
        if mode == 'off':
            return cls()

        def integer(name: str, default: int, low: int, high: int) -> int:
            raw = os.getenv(name)
            if raw is None or not raw.strip():
                return default
            value = raw.strip()
            if not re.fullmatch(r'[0-9]{1,5}', value):
                raise ApplicationError('WIKI_CONFIG_INVALID', f'{name}配置无效。', 503)
            parsed = int(value)
            if not low <= parsed <= high:
                raise ApplicationError('WIKI_CONFIG_INVALID', f'{name}超出允许范围。', 503)
            return parsed

        try:
            return cls(mode=mode,
                       max_topics=integer('RAG_WIKI_MAX_TOPICS', 2, 1, MAX_TOPICS_CEILING),
                       max_extra_chunks=integer('RAG_WIKI_MAX_EXTRA_CHUNKS', 4, 0, MAX_EXTRA_CEILING),
                       timeout_ms=integer('RAG_WIKI_TIMEOUT_MS', 120, 10, 5000))
        except ApplicationError:
            raise
        except ValueError:
            raise ApplicationError('WIKI_CONFIG_INVALID', 'Wiki检索配置无效。', 503) from None


class WikiIndexChanged(Exception):
    """Internal signal: discard mixed candidates and retry base retrieval once."""


class WikiFallback(Exception):
    """Internal bounded fallback to already-verified base results."""
    def __init__(self, reason: str):
        self.reason = reason
        super().__init__(reason)


def contains_phrase(normalized_query: str, term: str) -> bool:
    if len(term) < MIN_TRIGGER_LENGTH or term in GENERIC_TERMS:
        return False
    if term.isascii() and re.fullmatch(r'[a-z0-9 ]+', term):
        pattern = r'(?<![a-z0-9])' + re.escape(term) + r'(?![a-z0-9])'
        return re.search(pattern, normalized_query) is not None
    return term in normalized_query


def match_terms(rows, normalized_query: str) -> list[dict]:
    """Group SQL-filtered terms into topics ordered by longest phrase then topic_key."""
    matched: dict[str, dict] = {}
    for term, topic, revision in rows:
        if not contains_phrase(normalized_query, term.normalized_term):
            continue
        entry = matched.get(topic.id)
        if entry is None:
            entry = {'topic_id': topic.id, 'revision_id': revision.id, 'topic_key': topic.topic_key,
                     'domain': topic.domain, 'matched_terms': [], 'best_length': 0}
            matched[topic.id] = entry
        if term.normalized_term not in entry['matched_terms']:
            entry['matched_terms'].append(term.normalized_term)
        entry['best_length'] = max(entry['best_length'], len(term.normalized_term))
    ordered = sorted(matched.values(), key=lambda item: (-item['best_length'], item['topic_key'], item['topic_id']))
    for item in ordered:
        item['matched_terms'] = sorted(item['matched_terms'], key=lambda value: (-len(value), value))
    return ordered


def wiki_budget(candidate_k: int, max_extra_chunks: int) -> int:
    if candidate_k < 5:
        return 0
    return min(max_extra_chunks, min(ABS_MAX_BUDGET, candidate_k // 5))


def ordered_topic_chunks(claims: list[dict], documents: dict[str, dict]) -> list[str]:
    """Order evidence chunks of one topic, preferring distinct claims first."""
    ordered: list[str] = []
    seen: set[str] = set()
    max_evidence = max([len(claim.get('evidence') or []) for claim in claims] or [0])
    for evidence_index in range(max_evidence):
        for claim in claims:
            evidence_items = claim.get('evidence') or []
            if evidence_index >= len(evidence_items):
                continue
            chunk_id = evidence_items[evidence_index].get('chunk_id')
            if chunk_id in documents and chunk_id not in seen:
                seen.add(chunk_id)
                ordered.append(chunk_id)
    return ordered


def merge_candidates(base_documents: list[dict], topic_sequences: list[list[dict]], *, K: int, budget: int) -> dict:
    """Round-robin new evidence chunks into the base candidate front before rerank."""
    base = list(base_documents)
    base_ids = {doc['id'] for doc in base}
    extras: list[dict] = []
    selected: set[str] = set()
    positions = [0] * len(topic_sequences)
    if budget > 0:
        while len(extras) < budget:
            progressed = False
            for topic_index, sequence in enumerate(topic_sequences):
                while positions[topic_index] < len(sequence):
                    document = sequence[positions[topic_index]]
                    positions[topic_index] += 1
                    if document['id'] in base_ids or document['id'] in selected:
                        continue
                    selected.add(document['id'])
                    extras.append(document)
                    progressed = True
                    break
                if len(extras) >= budget:
                    break
            if not progressed:
                break
    extras = extras[:budget]
    if len(base) >= K:
        count = len(extras)
        kept = base[:max(0, K - count)]
        replaced = base[max(0, K - count):K]
        documents = kept + extras + base[K:]
    else:
        room = max(0, K - len(base))
        replaced = []
        extras = extras[:room]
        documents = base + extras
    return {'documents': documents, 'extras': extras, 'replaced': replaced, 'budget': budget}


def emit_wiki_metric(metrics: dict) -> None:
    observation = run_context.get()
    if observation is not None:
        event(observation, 'wiki_augment', **{key: metrics[key] for key in metrics
                                             if key in {'mode', 'outcome', 'matched_topics', 'valid_topics',
                                                        'extra_count', 'budget', 'K', 'base_count',
                                                        'embedding_calls', 'duration_ms', 'reason',
                                                        'topic_ids', 'extra_chunk_ids', 'replaced_chunk_ids',
                                                        'index_id'}})
    logger.info('wiki_augment mode=%s outcome=%s topics=%s extra=%s budget=%s embedding_calls=%s duration_ms=%.2f reason=%s',
                metrics.get('mode'), metrics.get('outcome'), metrics.get('valid_topics', 0),
                metrics.get('extra_count', 0), metrics.get('budget', 0), metrics.get('embedding_calls', 0),
                metrics.get('duration_ms', 0.0), metrics.get('reason') or '-')


def record_backend_skip(backend: str) -> None:
    try:
        config = WikiConfig.from_env()
    except ApplicationError:
        logger.warning('wiki_augment_skipped backend=%s reason=invalid_config', backend)
        return
    if config.mode != 'off':
        logger.warning('wiki_augment_skipped backend=%s mode=%s reason=unsupported_backend', backend, config.mode)


class WikiAugmentor:
    def __init__(self, database, dense, *, config: WikiConfig | None = None, clock=business_date):
        self.database = database
        self.dense = dense
        self.config = config or WikiConfig.from_env()
        self.clock = clock

    async def augment(self, query: str, base_documents: list[dict], top_k: int, *,
                      context: dict | None = None, candidate_k: int = 20,
                      capture_retry: bool = False) -> dict:
        started = perf_counter()
        mode = self.config.mode
        base = list(base_documents)
        if mode == 'off':
            return {'mode': mode, 'outcome': 'off', 'documents': base, 'metrics': {'mode': mode, 'outcome': 'off'}}
        try:
            result = await asyncio.wait_for(
                self._augment_core(query, base, top_k, context=context or {}, candidate_k=candidate_k),
                timeout=self.config.timeout_ms / 1000)
        except (TimeoutError, asyncio.TimeoutError):
            metrics = {'mode': mode, 'outcome': 'timeout', 'reason': 'timeout',
                       'duration_ms': (perf_counter() - started) * 1000, 'matched_topics': 0,
                       'valid_topics': 0, 'extra_count': 0, 'budget': 0,
                       'K': min(top_k, candidate_k), 'base_count': len(base), 'embedding_calls': 0}
            emit_wiki_metric(metrics)
            return {'mode': mode, 'outcome': 'timeout', 'documents': base, 'metrics': metrics}
        except WikiFallback as fallback:
            metrics = {'mode': mode, 'outcome': 'fallback', 'reason': fallback.reason,
                       'duration_ms': (perf_counter() - started) * 1000, 'matched_topics': 0,
                       'valid_topics': 0, 'extra_count': 0, 'budget': 0,
                       'K': min(top_k, candidate_k), 'base_count': len(base), 'embedding_calls': 0}
            emit_wiki_metric(metrics)
            return {'mode': mode, 'outcome': 'fallback', 'documents': base, 'metrics': metrics}
        metrics = result['metrics']
        metrics['duration_ms'] = (perf_counter() - started) * 1000
        emit_wiki_metric(metrics)
        documents = base if mode == 'shadow' else result['documents']
        return {'mode': mode, 'outcome': metrics['outcome'], 'documents': documents,
                'merged_documents': result['documents'], 'metrics': metrics}

    async def _augment_core(self, query: str, base: list[dict], top_k: int, *, context: dict,
                            candidate_k: int) -> dict:
        K = min(int(top_k), int(candidate_k))
        budget = wiki_budget(K, self.config.max_extra_chunks)
        if budget <= 0:
            return {'documents': list(base), 'metrics': {
                'mode': self.config.mode, 'outcome': 'no_budget', 'matched_topics': 0, 'valid_topics': 0,
                'extra_count': 0, 'budget': 0, 'K': K, 'base_count': len(base), 'embedding_calls': 0,
                'extra_chunk_ids': [], 'replaced_chunk_ids': [], 'topic_ids': []}}
        normalized_query = normalize_term(query)
        if not normalized_query:
            raise WikiFallback('empty_query')
        day = self.clock()
        identity = None
        embedding_calls = 0
        if not context.get('vector') or not context.get('index_id'):
            async with self.database.sessions() as session:
                index = await self.dense.active(session)
                expected = index.configuration['embedding_contract']
                index_id = index.id
            if not isinstance(expected, dict):
                raise ApplicationError('INDEX_INCOMPLETE', '活动索引缺少向量契约。', 503)
            vector = await self.dense.adapter.query(query, expected)
            embedding_calls = 1
            context = {**context, 'vector': vector, 'index_id': index_id, 'expected': expected}
        expected_index_id = context['index_id']
        async with self.database.sessions.begin() as session:
            if self.database.engine.dialect.name == 'postgresql':
                await session.execute(text('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY'))
            index = await self.dense.active(session)
            if index.id != expected_index_id:
                raise WikiIndexChanged()
            rows = await wiki_repo.matching_terms(session, collections=COLLECTIONS, active_index_id=index.id)
            candidates = match_terms(rows, normalized_query)
            valid_topics: list[dict] = []
            skipped: list[str] = []
            for candidate in candidates:
                topic = await wiki_repo.get_topic(session, candidate['topic_id'])
                revision = await wiki_repo.get_revision(session, candidate['revision_id'])
                if topic is None or revision is None or topic.scope != 'public' \
                        or topic.active_revision_id != revision.id or revision.status != 'published' \
                        or revision.index_id != index.id or topic.domain not in COLLECTIONS:
                    skipped.append('not_active')
                    continue
                dependency = await validate_revision_dependencies(
                    session, revision, topic, index=index, day=day)
                if not dependency['valid']:
                    skipped.append('stale')
                    continue
                snapshot = dependency.get('snapshot') or {}
                claims = list((revision.body_json or {}).get('claims') or [])
                chunk_ids = []
                seen = set()
                for claim in claims:
                    for evidence in claim.get('evidence') or []:
                        chunk_id = evidence.get('chunk_id')
                        if chunk_id not in seen:
                            seen.add(chunk_id)
                            chunk_ids.append(chunk_id)
                if not chunk_ids:
                    skipped.append('no_evidence')
                    continue
                valid_topics.append({
                    'topic': topic, 'revision': revision, 'candidate': candidate,
                    'claims': claims, 'chunk_ids': chunk_ids, 'snapshot': snapshot,
                })
                if len(valid_topics) >= self.config.max_topics:
                    break
            if not valid_topics:
                return {'documents': list(base), 'metrics': {
                    'mode': self.config.mode, 'outcome': 'no_match' if not candidates else 'stale',
                    'reason': 'no_matching_topic' if not candidates else (skipped[0] if skipped else 'stale'),
                    'matched_topics': len(candidates), 'valid_topics': 0, 'extra_count': 0,
                    'budget': budget, 'K': K, 'base_count': len(base), 'embedding_calls': embedding_calls,
                    'extra_chunk_ids': [], 'replaced_chunk_ids': [], 'topic_ids': [],
                    'index_id': index.id}}
            all_chunk_ids = list(dict.fromkeys(
                chunk_id for item in valid_topics for chunk_id in item['chunk_ids']))
            documents_by_chunk = await self._restricted_documents(session, context, index, all_chunk_ids)
        if self.database.engine.dialect.name == 'postgresql':
            async with self.database.sessions() as check:
                current = await check.scalar(select(RetrievalIndex.id).where(RetrievalIndex.active.is_(True)))
            if current != expected_index_id:
                raise WikiIndexChanged()
        topic_sequences: list[list[dict]] = []
        usable_topics: list[dict] = []
        for item in valid_topics:
            revision = item['revision']
            chunk_sequence = ordered_topic_chunks(item['claims'], documents_by_chunk)
            complete = True
            evidence_meta = {}
            for claim in item['claims']:
                for evidence in claim.get('evidence') or []:
                    evidence_meta.setdefault(evidence.get('chunk_id'), []).append(evidence)
            for chunk_id in item['chunk_ids']:
                document = documents_by_chunk.get(chunk_id)
                if document is None:
                    complete = False
                    break
                meta = document.get('metadata') or {}
                for evidence in evidence_meta.get(chunk_id, []):
                    start, end = evidence.get('start_offset'), evidence.get('end_offset')
                    quote = evidence.get('quote')
                    if (meta.get('document_id') != evidence.get('document_id')
                            or meta.get('version') != evidence.get('document_version')
                            or type(start) is not int or type(end) is not int or not isinstance(quote, str)
                            or not 0 <= start < end <= len(document.get('content', ''))
                            or document.get('content', '')[start:end] != quote):
                        complete = False
                        break
                if not complete:
                    break
            if not complete:
                continue
            sequence = [documents_by_chunk[chunk_id] for chunk_id in chunk_sequence]
            if not sequence:
                continue
            topic_sequences.append(sequence)
            usable_topics.append(item)
        if not topic_sequences:
            return {'documents': list(base), 'metrics': {
                'mode': self.config.mode, 'outcome': 'stale', 'reason': 'evidence_revalidation_failed',
                'matched_topics': len(candidates), 'valid_topics': 0, 'extra_count': 0,
                'budget': budget, 'K': K, 'base_count': len(base), 'embedding_calls': embedding_calls,
                'extra_chunk_ids': [], 'replaced_chunk_ids': [], 'topic_ids': [],
                'index_id': index.id}}
        merged = merge_candidates(base, topic_sequences, K=K, budget=budget)
        extra_count = len(merged['extras'])
        outcome = 'shadow_compared' if self.config.mode == 'shadow' else (
            'augmented' if extra_count else 'no_new_evidence')
        metrics = {
            'mode': self.config.mode, 'outcome': outcome,
            'matched_topics': len(candidates), 'valid_topics': len(usable_topics),
            'extra_count': extra_count, 'budget': budget, 'K': K, 'base_count': len(base),
            'embedding_calls': embedding_calls,
            'extra_chunk_ids': [doc['id'] for doc in merged['extras']],
            'replaced_chunk_ids': [doc['id'] for doc in merged['replaced']],
            'topic_ids': [item['topic'].id for item in usable_topics],
            'index_id': index.id,
        }
        if not extra_count:
            return {'documents': list(base), 'metrics': metrics}
        return {'documents': merged['documents'], 'metrics': metrics}

    async def _restricted_documents(self, session, context: dict, index, chunk_ids: list[str]) -> dict[str, dict]:
        if not chunk_ids:
            return {}
        if self.database.engine.dialect.name != 'postgresql':
            raise ApplicationError('PGVECTOR_REQUIRED', '主题页向量分数需要 PostgreSQL + pgvector。', 503)
        vector = context['vector']
        distance = KnowledgeEmbedding.embedding.cosine_distance(vector)
        day = self.clock()
        statement = select(KnowledgeChunk, KnowledgeDocument, RetrievalIndexDocument,
                           KnowledgeIngestion, distance.label('distance')).join(
            KnowledgeDocument, KnowledgeDocument.id == KnowledgeChunk.document_id).join(
            KnowledgeEmbedding, KnowledgeEmbedding.chunk_id == KnowledgeChunk.id).join(
            RetrievalIndexDocument, (RetrievalIndexDocument.document_id == KnowledgeDocument.id) & (
                RetrievalIndexDocument.index_id == KnowledgeEmbedding.index_id)).outerjoin(
            KnowledgeIngestion, KnowledgeIngestion.document_id == KnowledgeDocument.id).where(
            KnowledgeEmbedding.index_id == index.id,
            KnowledgeChunk.id.in_(chunk_ids),
            KnowledgeDocument.id.in_(current_document_ids(None, day)),
            KnowledgeDocument.domain.in_(COLLECTIONS),
            KnowledgeDocument.access_scope == 'public',
            ~KnowledgeDocument.source_type.startswith('synthetic'),
            ~KnowledgeDocument.source_type.startswith('test'),
            ~KnowledgeDocument.source_type.startswith('evaluation'),
            ~KnowledgeDocument.source_type.startswith('dataset'),
        )
        rows = (await session.execute(statement)).all()
        found: dict[str, dict] = {}
        for chunk, document, manifest, receipt, score_distance in rows:
            try:
                self.dense.validate_row(chunk, document, manifest, receipt)
                found[chunk.id] = self.dense.serialize(chunk, document, index, score_distance)
            except ApplicationError as error:
                if error.code.startswith('RETRIEVAL_AUTHORIZATION'):
                    raise
                continue
        return found
