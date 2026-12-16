"""Shared public-input snapshot, bounded batch planning and evidence validation.

Only public, currently-effective documents in one active dense index and one
topic selector whitelist enter a snapshot. Read-side revalidation and offline
compilation reuse these functions so invalidation rules cannot drift.
"""
from __future__ import annotations

import hashlib
import json
from datetime import date
from typing import Any

from sqlalchemy import select

from smart_cs.db.models import (
    KnowledgeChunk, KnowledgeDocument, KnowledgeIngestion, RetrievalIndexDocument,
    WikiRevision, WikiTopic,
)
from smart_cs.retrieval.indexes import chunk_state, digest, document_state
from smart_cs.retrieval.policy import COLLECTIONS, current_document_ids
from smart_cs.schemas.errors import ApplicationError
from smart_cs.schemas.wiki import check_term, normalize_term

MAX_DOCUMENTS = 8
MAX_CHUNKS_PER_BATCH = 12
MAX_BATCHES = 4
MAX_BATCH_CHARS = 12000
BATCH_PROTOCOL = 'wiki-batches-v1'
MANIFEST_SCHEMA = 'wiki-input-manifest-v1'

_NEGATION_MARKERS = ('不', '无', '未', '禁止', '不得', '除外', '无需', '不能', '否')


def stable_digest(value: Any) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False, default=str).encode()).hexdigest()


def source_family(document: KnowledgeDocument, receipt: KnowledgeIngestion | None) -> str:
    if receipt is not None:
        return receipt.source_key
    meta = document.metadata_json or {}
    return str(meta.get('source_key') or document.id)


def canonical_selector(domain: str, selector: dict) -> dict:
    return {
        'domain': domain,
        'source_families': sorted(set(selector.get('source_families') or [])),
        'topic_terms': list(selector.get('topic_terms') or []),
    }


def topic_selector(topic: WikiTopic) -> dict:
    value = topic.selector_json or {}
    if not isinstance(value, dict) or not value.get('source_families') or not value.get('topic_terms'):
        raise ApplicationError('WIKI_SELECTOR_INVALID', '主题选材配置无效。', 409)
    return value


def _validate_index_chunks(manifest_row, document, receipt, chunks):
    from smart_cs.retrieval.dense import DenseRetriever
    by_id = {chunk.id: chunk for chunk in chunks}
    expected = manifest_row.snapshot.get('chunks') or {}
    if len(by_id) != len(chunks) or set(expected) != set(by_id) or len(by_id) != manifest_row.chunk_count:
        raise ApplicationError('INDEX_INCOMPLETE', '索引清单中的切片成员不完整，请重建索引。', 503)
    for chunk in chunks:
        if chunk.document_id != document.id:
            raise ApplicationError('INDEX_INCOMPLETE', '索引切片与文档归属不一致。', 503)
        DenseRetriever.validate_row(chunk, document, manifest_row, receipt)
        if hashlib.sha256(chunk.content.encode()).hexdigest() != chunk.content_hash:
            raise ApplicationError('INDEX_CHUNK_STALE', '切片内容哈希不匹配。', 503)


async def build_public_input_snapshot(session, *, index, domain: str, selector: dict, day: date) -> dict:
    """Resolve public inputs in one active index. Raises INDEX_* on tampering."""
    families = set(selector.get('source_families') or [])
    if domain not in COLLECTIONS or not families or index is None:
        raise ApplicationError('WIKI_SELECTOR_INVALID', '主题领域、来源族或活动索引无效。', 409)
    public_ids = current_document_ids(None, day)
    rows = (await session.execute(select(KnowledgeDocument, RetrievalIndexDocument, KnowledgeIngestion).join(
        RetrievalIndexDocument, (RetrievalIndexDocument.document_id == KnowledgeDocument.id) & (
            RetrievalIndexDocument.index_id == index.id)).outerjoin(
        KnowledgeIngestion, KnowledgeIngestion.document_id == KnowledgeDocument.id).where(
        KnowledgeDocument.id.in_(public_ids),
        KnowledgeDocument.domain == domain,
        KnowledgeDocument.access_scope == 'public',
        ~KnowledgeDocument.source_type.startswith('synthetic'),
        ~KnowledgeDocument.source_type.startswith('test'),
        ~KnowledgeDocument.source_type.startswith('evaluation'),
        ~KnowledgeDocument.source_type.startswith('dataset'),
    ).order_by(KnowledgeDocument.id))).all()
    selected = []
    for document, manifest_row, receipt in rows:
        family = source_family(document, receipt)
        if family in families:
            selected.append((family, document, manifest_row, receipt))
    selected.sort(key=lambda item: (item[0], item[1].id))
    if len(selected) > MAX_DOCUMENTS:
        raise ApplicationError('WIKI_INPUT_TOO_LARGE',
                               f'主题选材包含 {len(selected)} 份公开文档，首版每主题最多 {MAX_DOCUMENTS} 份；请拆分主题。', 409)
    records = []
    chunk_index: dict[str, dict] = {}
    row_map: dict[str, dict] = {}
    total_chunks = 0
    for family, document, manifest_row, receipt in selected:
        chunk_ids = list((manifest_row.snapshot.get('chunks') or {}).keys())
        chunks = list((await session.scalars(select(KnowledgeChunk).where(
            KnowledgeChunk.document_id == document.id, KnowledgeChunk.id.in_(chunk_ids)).order_by(
            KnowledgeChunk.ordinal, KnowledgeChunk.id))).all()) if chunk_ids else []
        _validate_index_chunks(manifest_row, document, receipt, chunks)
        chunk_records = {}
        for chunk in chunks:
            signature = digest(chunk_state(chunk))
            chunk_records[chunk.id] = {
                'ordinal': chunk.ordinal,
                'chunk_set': chunk.chunk_set,
                'content_hash': chunk.content_hash,
                'chunk_fingerprint': signature,
                'heading': chunk.heading,
                'source_page': chunk.source_page,
                'anchor': chunk.anchor,
                'kind': chunk.kind,
                'locator': chunk.locator,
            }
        record = {
            'document_id': document.id,
            'source_family': family,
            'source': document.source,
            'title': document.title,
            'version': document.version,
            'domain': document.domain,
            'access_scope': document.access_scope,
            'owner_id': document.owner_id,
            'effective_from': document.effective_from,
            'effective_until': document.effective_until,
            'content_hash': document.content_hash,
            'document_fingerprint': manifest_row.document_fingerprint,
            'chunk_fingerprint': manifest_row.chunk_fingerprint,
            'chunk_set': manifest_row.chunk_set,
            'chunk_count': manifest_row.chunk_count,
            'chunks': chunk_records,
        }
        records.append(record)
        total_chunks += len(chunks)
        row_map[document.id] = {'document': document, 'receipt': receipt, 'manifest': manifest_row,
                                'chunks': chunks, 'family': family, 'record': record}
        for chunk in chunks:
            chunk_index[chunk.id] = {'chunk': chunk, 'document': document, 'manifest': manifest_row,
                                     'receipt': receipt, 'family': family, 'record': record}
    selector_canonical = canonical_selector(domain, selector)
    manifest = {
        'schema': MANIFEST_SCHEMA,
        'index_id': index.id,
        'domain': domain,
        'selector': selector_canonical,
        'documents': records,
        'document_count': len(records),
        'chunk_count': total_chunks,
    }
    input_hash = stable_digest(manifest)
    return {
        'topic_key': None,
        'domain': domain,
        'selector': selector_canonical,
        'index_id': index.id,
        'as_of': day.isoformat(),
        'input_hash': input_hash,
        'manifest': manifest,
        'rows': row_map,
        'chunks': chunk_index,
    }


def plan_batches(snapshot: dict, *, chunks_per_batch: int = MAX_CHUNKS_PER_BATCH,
                 max_batches: int = MAX_BATCHES, max_batch_chars: int = MAX_BATCH_CHARS) -> list[dict]:
    """Build deterministic extraction batches; never truncate silently."""
    items = []
    for record in snapshot['manifest']['documents']:
        for chunk_id, info in sorted(record['chunks'].items(), key=lambda pair: (pair[1]['ordinal'], pair[0])):
            entry = snapshot['chunks'][chunk_id]
            chunk = entry['chunk']
            document = entry['document']
            items.append({
                'chunk_id': chunk.id,
                'document_id': document.id,
                'document_version': document.version,
                'document_fingerprint': entry['manifest'].document_fingerprint,
                'chunk_hash': chunk.content_hash,
                'source': document.source,
                'title': document.title,
                'source_family': entry['family'],
                'ordinal': chunk.ordinal,
                'heading': chunk.heading,
                'source_page': chunk.source_page,
                'anchor': chunk.anchor,
                'locator': chunk.locator,
                'content': chunk.content,
            })
    if not items:
        return []
    batches: list[dict] = []
    for start in range(0, len(items), chunks_per_batch):
        chunk_group = items[start:start + chunks_per_batch]
        chars = sum(len(item['content']) for item in chunk_group)
        if chars > max_batch_chars:
            raise ApplicationError('WIKI_BUDGET_EXCEEDED',
                                   f'单批切片正文共 {chars} 字符，超过每批 {max_batch_chars} 字符预算；请拆分主题。', 409)
        batches.append({'batch_no': len(batches) + 1, 'chunks': chunk_group, 'characters': chars})
    if len(batches) > max_batches:
        raise ApplicationError('WIKI_BUDGET_EXCEEDED',
                               f'主题需要 {len(batches)} 批提取，超过首版 {max_batches} 批预算；请拆分主题。', 409)
    return batches


def _occurrences(text: str, needle: str) -> list[int]:
    positions: list[int] = []
    start = 0
    while True:
        found = text.find(needle, start)
        if found < 0:
            return positions
        positions.append(found)
        start = found + 1


def _locator_json(entry: dict) -> dict:
    chunk = entry['chunk']
    document = entry['document']
    return {
        'document_id': document.id,
        'source': document.source,
        'title': document.title,
        'page': chunk.source_page,
        'heading': chunk.heading,
        'anchor': chunk.anchor,
        'kind': chunk.kind,
        'chunk_set': chunk.chunk_set,
        'locator': chunk.locator,
        'index_id': None,
    }


def resolve_evidence(snapshot: dict, evidence: dict) -> tuple[dict | None, str | None]:
    """Resolve one evidence item to a verbatim, offset-bound record or an error code."""
    entry = snapshot['chunks'].get(evidence.get('chunk_id'))
    if entry is None:
        return None, 'WIKI_EVIDENCE_NOT_IN_INPUT'
    chunk = entry['chunk']
    quote = evidence.get('quote')
    if not isinstance(quote, str) or not quote or not quote.strip():
        return None, 'WIKI_QUOTE_MISSING'
    content = chunk.content
    positions = _occurrences(content, quote)
    if not positions:
        return None, 'WIKI_QUOTE_NOT_FOUND'
    start = evidence.get('start_offset')
    end = evidence.get('end_offset')
    if start is not None or end is not None:
        if type(start) is not int or type(end) is not int or not 0 <= start < end <= len(content) or content[start:end] != quote:
            return None, 'WIKI_QUOTE_OFFSET_MISMATCH'
    else:
        if len(positions) != 1:
            return None, 'WIKI_QUOTE_AMBIGUOUS'
        start = positions[0]
        end = start + len(quote)
    locator = _locator_json(entry)
    locator['index_id'] = snapshot['index_id']
    return {
        'chunk_id': chunk.id,
        'document_id': entry['document'].id,
        'document_version': entry['document'].version,
        'document_fingerprint': entry['manifest'].document_fingerprint,
        'chunk_hash': chunk.content_hash,
        'quote': quote,
        'start_offset': start,
        'end_offset': end,
        'locator_json': locator,
    }, None


def validate_content(snapshot: dict, content: dict, *, topic_key: str, selector_terms: list[str],
                     declared_conflicts: list[dict] | None = None, known_topics: dict[str, str] | None = None) -> dict:
    """Validate a compiled/manual page against a snapshot and return normalized body + errors."""
    errors: list[dict] = []
    warnings: list[dict] = []
    title = str(content.get('title') or '').strip()
    if not 1 <= len(title) <= 300:
        errors.append({'code': 'WIKI_TITLE_INVALID', 'message': '主题标题缺失或过长。'})
    aliases: list[str] = []
    for raw in content.get('aliases') or []:
        try:
            normalized = check_term(raw)
        except ValueError:
            errors.append({'code': 'WIKI_ALIAS_TOO_BROAD', 'value': str(raw)[:80],
                           'message': '别名需为不少于3个字符的完整短语，禁止宽泛单词。'})
            continue
        if normalized not in aliases:
            aliases.append(normalized)
    if len(aliases) > 20:
        errors.append({'code': 'WIKI_ALIAS_LIMIT', 'message': '别名数量超过上限。'})
        aliases = aliases[:20]
    grouped: dict[str, list[dict]] = {}
    order: list[str] = []
    for raw_claim in content.get('claims') or []:
        key = raw_claim.get('key')
        statement = str(raw_claim.get('statement') or '').strip()
        conditions = [str(item).strip() for item in (raw_claim.get('conditions') or []) if str(item).strip()]
        exceptions = [str(item).strip() for item in (raw_claim.get('exceptions') or []) if str(item).strip()]
        evidence_rows = []
        unresolved = []
        evidence_items = raw_claim.get('evidence') or []
        if not evidence_items:
            errors.append({'code': 'WIKI_CLAIM_NO_EVIDENCE', 'claim_key': key, 'message': '断言缺少引文。'})
        for item in evidence_items:
            resolved, error = resolve_evidence(snapshot, item)
            if error:
                errors.append({'code': error, 'claim_key': key, 'chunk_id': str(item.get('chunk_id'))[:100],
                               'message': '引文无法逐字绑定到选材范围内的原文切片。'})
                unresolved.append({**item, 'error': error})
            else:
                evidence_rows.append(resolved)
        if not statement:
            errors.append({'code': 'WIKI_STATEMENT_EMPTY', 'claim_key': key, 'message': '断言内容为空。'})
        if not evidence_rows and evidence_items:
            errors.append({'code': 'WIKI_CLAIM_NO_VALID_EVIDENCE', 'claim_key': key, 'message': '断言没有通过校验的引文。'})
        entry = {
            'key': key, 'statement': statement, 'conditions': conditions, 'exceptions': exceptions,
            'conflict_state': 'none', 'evidence': evidence_rows, 'unresolved_evidence': unresolved,
        }
        if key not in grouped:
            grouped[key] = [entry]
            order.append(key)
        else:
            grouped[key].append(entry)
    merged_claims: list[dict] = []
    conflict_keys: set[str] = set()
    for key in order:
        versions = grouped[key]
        signature = lambda item: (item['statement'], tuple(item['conditions']), tuple(item['exceptions']))
        signatures = {signature(item) for item in versions}
        if len(versions) > 1:
            if len(signatures) > 1:
                conflict_keys.add(key)
                errors.append({'code': 'WIKI_CONFLICT_UNRESOLVED', 'claim_key': key,
                               'message': '同一断言键出现不一致的陈述、条件或例外。'})
                for item in versions:
                    item['conflict_state'] = 'conflict'
            merged_evidence = []
            seen_ev = set()
            for item in versions:
                for ev in item['evidence']:
                    marker = (ev['chunk_id'], ev['start_offset'], ev['end_offset'], ev['quote'])
                    if marker not in seen_ev:
                        seen_ev.add(marker)
                        merged_evidence.append(ev)
            versions[0]['evidence'] = merged_evidence
        merged_claims.append(versions[0])
    for conflict in declared_conflicts or []:
        keys = [key for key in conflict.get('keys') or [] if key in grouped]
        if not keys:
            warnings.append({'code': 'WIKI_CONFLICT_KEY_UNKNOWN', 'message': '模型声明的冲突未匹配到断言键。'})
            continue
        for key in keys:
            conflict_keys.add(key)
            for claim in merged_claims:
                if claim['key'] == key:
                    claim['conflict_state'] = 'conflict'
            errors.append({'code': 'WIKI_CONFLICT_UNRESOLVED', 'claim_key': key,
                           'message': '资料存在未解决冲突，需人工审阅。'})
    for claim in merged_claims:
        if claim['key'] in conflict_keys:
            claim['conflict_state'] = 'conflict'
        combined = ''.join(ev['quote'] for ev in claim['evidence'])
        if any(marker in claim['statement'] and marker not in combined for marker in _NEGATION_MARKERS):
            warnings.append({'code': 'WIKI_NEGATION_REVIEW_REQUIRED', 'claim_key': claim['key'],
                             'message': '断言包含否定/限制语义，请人工对照原文核实。'})
    related: list[str] = []
    for target in content.get('related_topics') or []:
        if target == topic_key:
            errors.append({'code': 'WIKI_LINK_SELF', 'value': target, 'message': '主题页不能链接自己。'})
            continue
        if known_topics is not None and target not in known_topics:
            warnings.append({'code': 'WIKI_LINK_UNKNOWN', 'value': target, 'message': '关联主题不存在，已忽略。'})
            continue
        if target not in related:
            related.append(target)
    for index, claim in enumerate(merged_claims):
        claim['position'] = index
    open_questions = [str(item).strip()[:500] for item in (content.get('open_questions') or []) if str(item).strip()][:20]
    normalized = {
        'topic_key': topic_key,
        'title': title,
        'aliases': aliases,
        'claims': [{key: claim[key] for key in [
            'key', 'statement', 'conditions', 'exceptions', 'conflict_state', 'evidence', 'position']}
            for claim in merged_claims],
        'related_topics': related,
        'open_questions': open_questions,
    }
    normalized_hash = content_hash(normalized)
    status = 'blocked' if errors else 'in_review'
    terms = build_terms(selector_terms, aliases)
    return {
        'normalized': normalized,
        'content_hash': normalized_hash,
        'errors': errors,
        'warnings': warnings,
        'conflict_keys': sorted(conflict_keys),
        'status': status,
        'terms': terms,
        'raw_claims': merged_claims,
    }


def content_hash(normalized: dict) -> str:
    canonical = {
        'title': normalized.get('title', ''),
        'aliases': list(normalized.get('aliases') or []),
        'claims': [
            {
                'key': claim.get('key'),
                'statement': claim.get('statement'),
                'conditions': list(claim.get('conditions') or []),
                'exceptions': list(claim.get('exceptions') or []),
                'evidence': [
                    {key: ev.get(key) for key in [
                        'chunk_id', 'document_id', 'document_version', 'document_fingerprint',
                        'chunk_hash', 'quote', 'start_offset', 'end_offset']}
                    for ev in (claim.get('evidence') or [])
                ],
            }
            for claim in (normalized.get('claims') or [])
        ],
        'related_topics': list(normalized.get('related_topics') or []),
        'open_questions': list(normalized.get('open_questions') or []),
    }
    return stable_digest(canonical)


def build_terms(selector_terms: list[str], aliases: list[str]) -> list[dict]:
    terms: dict[str, str] = {}
    for raw in selector_terms:
        normalized = check_term(raw)
        terms.setdefault(normalized, 'term')
    for raw in aliases:
        normalized = check_term(raw)
        terms[normalized] = 'alias'
    return [{'normalized_term': term, 'term_type': kind} for term, kind in terms.items()]


async def validate_revision_dependencies(session, revision: WikiRevision, topic: WikiTopic, *, index, day: date,
                                         snapshot: dict | None = None) -> dict:
    """Recompute the full selector snapshot and every evidence binding for a revision."""
    reasons: list[str] = []
    if revision is None or revision.topic_id != topic.id:
        return {'valid': False, 'reasons': ['WIKI_REVISION_TOPIC_MISMATCH'], 'snapshot': snapshot}
    if index is None:
        return {'valid': False, 'reasons': ['ACTIVE_VECTOR_INDEX_MISSING'], 'snapshot': snapshot}
    if revision.index_id != index.id:
        return {'valid': False, 'reasons': ['WIKI_INDEX_CHANGED'], 'snapshot': snapshot}
    selector = topic_selector(topic)
    if snapshot is None:
        try:
            snapshot = await build_public_input_snapshot(session, index=index, domain=topic.domain, selector=selector, day=day)
        except ApplicationError as error:
            return {'valid': False, 'reasons': [error.code], 'snapshot': None}
    if snapshot['input_hash'] != revision.input_hash:
        reasons.append('WIKI_INPUT_CHANGED')
    body = revision.body_json or {}
    normalized = {
        'title': body.get('title', revision.title),
        'aliases': body.get('aliases') or [],
        'claims': body.get('claims') or [],
        'related_topics': body.get('related_topics') or [],
        'open_questions': body.get('open_questions') or [],
    }
    if content_hash(normalized) != revision.content_hash:
        reasons.append('WIKI_CONTENT_HASH_MISMATCH')
    claims = body.get('claims') or []
    if not claims:
        reasons.append('WIKI_CLAIMS_MISSING')
    for claim in claims:
        if claim.get('conflict_state') in {'conflict', 'unresolved'}:
            reasons.append('WIKI_CONFLICT_UNRESOLVED')
            break
        evidence_items = claim.get('evidence') or []
        if not evidence_items:
            reasons.append('WIKI_CLAIM_NO_EVIDENCE')
        for evidence in evidence_items:
            entry = snapshot['chunks'].get(evidence.get('chunk_id'))
            if entry is None:
                reasons.append('WIKI_EVIDENCE_NOT_CURRENT')
                continue
            chunk = entry['chunk']
            document = entry['document']
            manifest_row = entry['manifest']
            if (evidence.get('document_id') != document.id
                    or evidence.get('document_version') != document.version
                    or evidence.get('document_fingerprint') != manifest_row.document_fingerprint
                    or evidence.get('chunk_hash') != chunk.content_hash
                    or hashlib.sha256(chunk.content.encode()).hexdigest() != chunk.content_hash):
                reasons.append('WIKI_EVIDENCE_CHANGED')
                continue
            start, end = evidence.get('start_offset'), evidence.get('end_offset')
            quote = evidence.get('quote')
            if (type(start) is not int or type(end) is not int or not isinstance(quote, str)
                    or not 0 <= start < end <= len(chunk.content) or chunk.content[start:end] != quote):
                reasons.append('WIKI_QUOTE_INVALID')
    return {'valid': not reasons, 'reasons': sorted(set(reasons)), 'snapshot': snapshot}


async def mark_topics_stale_for_documents(session, document_ids: list[str], *, families: set[str] | None = None,
                                          reason_code: str = 'SOURCE_CHANGED') -> list[str]:
    """Admin publish/withdraw hook: mark affected published/in-review revisions stale."""
    if not document_ids and not families:
        return []
    from uuid import uuid4
    from smart_cs.db.models import utcnow, WikiEvent
    ids = set(document_ids or [])
    family_set = set(families or [])
    revisions = (await session.scalars(select(WikiRevision).where(
        WikiRevision.status.in_(['published', 'in_review'])))).all()
    affected: list[str] = []
    for revision in revisions:
        manifest = revision.input_manifest_json or {}
        docs = manifest.get('documents') or []
        if any(doc.get('document_id') in ids or doc.get('source_family') in family_set for doc in docs):
            revision.status = 'stale'
            topic = await session.get(WikiTopic, revision.topic_id)
            if topic is not None:
                topic.updated_at = utcnow()
            session.add(WikiEvent(id=uuid4().hex, topic_id=revision.topic_id, revision_id=revision.id,
                                  actor_id=None, event_type='stale_marked', reason_code=reason_code,
                                  request_id=None, payload={'revision_id': revision.id, 'document_ids': sorted(ids),
                                                           'source_families': sorted(family_set)}))
            affected.append(revision.topic_id)
    return affected


async def mark_topics_stale_for_index(session, new_index_id: str, *, reason_code: str = 'INDEX_CHANGED') -> list[str]:
    from uuid import uuid4
    from smart_cs.db.models import utcnow, WikiEvent
    revisions = (await session.scalars(select(WikiRevision).where(
        WikiRevision.status.in_(['published', 'in_review']),
        WikiRevision.index_id != new_index_id))).all()
    affected: list[str] = []
    for revision in revisions:
        revision.status = 'stale'
        topic = await session.get(WikiTopic, revision.topic_id)
        if topic is not None:
            topic.updated_at = utcnow()
        session.add(WikiEvent(id=uuid4().hex, topic_id=revision.topic_id, revision_id=revision.id,
                              actor_id=None, event_type='stale_marked', reason_code=reason_code,
                              request_id=None, payload={'revision_id': revision.id, 'index_id': new_index_id}))
        affected.append(revision.topic_id)
    return affected


async def unclassified_source_families(session, *, index, domain: str, selector: dict, day: date) -> list[str]:
    """Public current sources in the same domain outside the topic whitelist (pending hint only)."""
    if index is None:
        return []
    selected = set(selector.get('source_families') or [])
    public_ids = current_document_ids(None, day)
    rows = (await session.execute(select(KnowledgeDocument, KnowledgeIngestion).join(
        RetrievalIndexDocument, (RetrievalIndexDocument.document_id == KnowledgeDocument.id) & (
            RetrievalIndexDocument.index_id == index.id)).outerjoin(
        KnowledgeIngestion, KnowledgeIngestion.document_id == KnowledgeDocument.id).where(
        KnowledgeDocument.id.in_(public_ids),
        KnowledgeDocument.domain == domain,
        KnowledgeDocument.access_scope == 'public',
        ~KnowledgeDocument.source_type.startswith('synthetic'),
        ~KnowledgeDocument.source_type.startswith('test'),
        ~KnowledgeDocument.source_type.startswith('evaluation'),
        ~KnowledgeDocument.source_type.startswith('dataset'),
    ))).all()
    families = {source_family(document, receipt) for document, receipt in rows if source_family(document, receipt) not in selected}
    return sorted(families)
