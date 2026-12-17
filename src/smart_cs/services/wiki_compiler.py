"""Offline LLM Wiki compiler: bounded batches, strict validation and fenced drafts.

The model only proposes structured content. Server code owns identity, hashes,
quote offsets, revision numbers and state. Model calls occur outside database
transactions; the final draft write rechecks the task lease and input summary.
"""
from __future__ import annotations

import asyncio
import json
from time import perf_counter
from uuid import uuid4

from langchain_core.messages import HumanMessage, SystemMessage
from pydantic import ValidationError
from sqlalchemy import select

from smart_cs.db.models import BackgroundJob, WikiRevision, WikiTopic, utcnow
from smart_cs.observability.models import invoke_model
from smart_cs.prompts import get_prompt
from smart_cs.repositories import wiki as wiki_repo
from smart_cs.schemas.errors import ApplicationError
from smart_cs.schemas.jobs import WikiCompileWork
from smart_cs.schemas.wiki import (
    WikiExtractOutput, WikiMergeOutput, normalize_term,
)
from smart_cs.services.approvals import aware
from smart_cs.services.wiki_inputs import (
    BATCH_PROTOCOL, MAX_BATCH_CHARS, MAX_BATCHES, MAX_CHUNKS_PER_BATCH,
    MAX_DOCUMENTS, build_public_input_snapshot, canonical_selector, content_hash,
    plan_batches, resolve_evidence, stable_digest, topic_selector, validate_content,
)
from smart_cs.retrieval.policy import business_date

PROTOCOL = 'wiki-compile-v1'
OUTPUT_SCHEMA = 'wiki-page-v1'
PROMPT_ROLE = 'knowledge_rag'
PROMPT_NAME = 'wiki_compile'
COMPILER_TIMEOUT_SECONDS = 60.0


def default_model_identity() -> str:
    try:
        from smart_cs.models import resolve_agent_model_settings
        return resolve_agent_model_settings('knowledge_rag').model_name
    except Exception:
        return 'unconfigured-knowledge_rag'


def compiler_settings() -> dict:
    return {
        'max_documents': MAX_DOCUMENTS,
        'chunks_per_batch': MAX_CHUNKS_PER_BATCH,
        'max_batches': MAX_BATCHES,
        'max_batch_chars': MAX_BATCH_CHARS,
        'batch_protocol': BATCH_PROTOCOL,
    }


def compiler_identity(model_identity: str | None = None, *, prompt_version: str | None = None,
                      settings: dict | None = None) -> dict:
    prompt = get_prompt(PROMPT_ROLE, PROMPT_NAME, prompt_version)
    return {
        'protocol': PROTOCOL,
        'model': model_identity or default_model_identity(),
        'prompt': {'key': prompt.key, 'version': prompt.version, 'sha256': prompt.sha256},
        'output_schema': OUTPUT_SCHEMA,
        'settings': settings or compiler_settings(),
    }


def compiler_fingerprint(model_identity: str | None = None) -> str:
    return stable_digest(compiler_identity(model_identity))


def default_model():
    """Reuse the existing knowledge_rag model configuration for offline compilation."""
    import httpx
    from langchain_openai import ChatOpenAI
    from smart_cs.models import resolve_agent_model_settings
    settings = resolve_agent_model_settings('knowledge_rag')
    if not settings.api_key or settings.api_key == 'sk-your-openai-api-key':
        raise ApplicationError('WIKI_MODEL_UNAVAILABLE', '未配置 knowledge_rag 模型凭据，无法编译主题页。', 503)
    return ChatOpenAI(
        model=settings.model_name, api_key=settings.api_key, base_url=settings.base_url,
        temperature=settings.temperature, timeout=settings.timeout, max_retries=0,
        **({'reasoning_effort': settings.reasoning_effort} if settings.reasoning_effort else {}),
        disable_streaming=True,
        http_client=httpx.Client(trust_env=settings.use_system_proxy),
        http_async_client=httpx.AsyncClient(trust_env=settings.use_system_proxy),
    )


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError('Duplicate JSON key')
        result[key] = value
    return result


def parse_strict_json(content) -> dict:
    if not isinstance(content, str) or len(content) > 200000:
        raise ValueError('Invalid structured response')
    text = content.strip()
    if text.startswith('```json\n') and text.endswith('\n```'):
        text = text[8:-4]
    elif text.startswith('```\n') and text.endswith('\n```'):
        text = text[4:-4]
    value = json.loads(text, object_pairs_hook=_unique_object)
    if not isinstance(value, dict):
        raise ValueError('Expected a JSON object')
    return value


def _usage(response) -> dict:
    usage = getattr(response, 'usage_metadata', None)
    if not isinstance(usage, dict) or not usage:
        meta = getattr(response, 'response_metadata', None) or {}
        if not isinstance(meta, dict):
            meta = {}
        usage = meta.get('token_usage') or meta.get('usage') or {}
    if not isinstance(usage, dict):
        usage = {}
    def pick(*keys):
        for key in keys:
            value = usage.get(key)
            if isinstance(value, int) and not isinstance(value, bool) and 0 <= value < 2**62:
                return value
        return None
    return {'input_tokens': pick('input_tokens', 'prompt_tokens'),
            'output_tokens': pick('output_tokens', 'completion_tokens'),
            'total_tokens': pick('total_tokens')}


class WikiCompiler:
    def __init__(self, database, *, model=None, clock=business_date, prompt_version: str | None = None,
                 model_identity: str | None = None, max_documents: int = MAX_DOCUMENTS,
                 chunks_per_batch: int = MAX_CHUNKS_PER_BATCH, max_batches: int = MAX_BATCHES,
                 max_batch_chars: int = MAX_BATCH_CHARS, timeout_seconds: float = COMPILER_TIMEOUT_SECONDS):
        self.database = database
        self._model = model
        self.clock = clock
        self.prompt = get_prompt(PROMPT_ROLE, PROMPT_NAME, prompt_version)
        self.model_identity = model_identity or default_model_identity()
        self.max_documents = max_documents
        self.chunks_per_batch = chunks_per_batch
        self.max_batches = max_batches
        self.max_batch_chars = max_batch_chars
        self.timeout_seconds = timeout_seconds
        self.settings = {
            'max_documents': max_documents, 'chunks_per_batch': chunks_per_batch,
            'max_batches': max_batches, 'max_batch_chars': max_batch_chars,
            'batch_protocol': BATCH_PROTOCOL,
        }
        self.compiler_hash = stable_digest(compiler_identity(self.model_identity, prompt_version=prompt_version,
                                                              settings=self.settings))
        self.calls: list[dict] = []

    def model(self):
        if self._model is None:
            self._model = default_model()
        return self._model

    async def _invoke(self, stage: str, batch_no: int, payload: dict):
        model = self.model()
        messages = [
            SystemMessage(content=self.prompt.system),
            HumanMessage(content=json.dumps({'stage': stage, 'schema': OUTPUT_SCHEMA, **payload},
                                            ensure_ascii=False, sort_keys=True)),
        ]
        started = perf_counter()
        record = {'stage': stage, 'batch': batch_no, 'status': 'failed', 'error_code': None,
                  'input_chars': len(messages[-1].content), 'duration_ms': 0.0,
                  'input_tokens': None, 'output_tokens': None, 'total_tokens': None}
        try:
            response = await asyncio.wait_for(invoke_model(model, messages), timeout=self.timeout_seconds)
        except (TimeoutError, asyncio.TimeoutError):
            record.update(error_code='WIKI_MODEL_TIMEOUT', duration_ms=(perf_counter() - started) * 1000)
            self.calls.append(record)
            raise ApplicationError('WIKI_MODEL_TIMEOUT', '主题页编译模型调用超时，未写入草稿。', 504) from None
        except ApplicationError as error:
            record.update(error_code=error.code, duration_ms=(perf_counter() - started) * 1000)
            self.calls.append(record)
            raise
        except Exception:
            record.update(error_code='WIKI_MODEL_UNAVAILABLE', duration_ms=(perf_counter() - started) * 1000)
            self.calls.append(record)
            raise ApplicationError('WIKI_MODEL_UNAVAILABLE', '主题页编译模型暂时不可用，未写入草稿。', 503) from None
        content = getattr(response, 'content', None)
        meta = getattr(response, 'response_metadata', None) or {}
        finish = meta.get('finish_reason') if isinstance(meta, dict) else None
        record.update(duration_ms=(perf_counter() - started) * 1000, output_chars=len(content) if isinstance(content, str) else 0,
                      **{key: value for key, value in _usage(response).items() if value is not None})
        if finish in {'length', 'max_tokens'}:
            record.update(status='failed', error_code='WIKI_OUTPUT_TRUNCATED')
            self.calls.append(record)
            raise ApplicationError('WIKI_OUTPUT_TRUNCATED', '编译模型输出被截断，未写入草稿。', 409)
        try:
            parsed = parse_strict_json(content)
        except (ValueError, json.JSONDecodeError):
            record.update(status='failed', error_code='WIKI_INVALID_OUTPUT')
            self.calls.append(record)
            raise ApplicationError('WIKI_INVALID_OUTPUT', '编译模型输出不是合法 JSON 对象，未写入草稿。', 409) from None
        record['status'] = 'succeeded'
        self.calls.append(record)
        return parsed

    def _parse_output(self, model_cls, value: dict):
        try:
            return model_cls.model_validate(value)
        except ValidationError:
            raise ApplicationError('WIKI_INVALID_OUTPUT', '编译模型输出不符合严格 JSON 契约，未写入草稿。', 409) from None

    async def _load_context(self, session, topic_id: str, *, require_index: bool = True):
        topic = await wiki_repo.get_topic(session, topic_id)
        if topic is None:
            raise ApplicationError('WIKI_TOPIC_NOT_FOUND', '主题页不存在。', 404)
        selector = topic_selector(topic)
        index = await wiki_repo.active_index(session)
        if index is None and require_index:
            raise ApplicationError('ACTIVE_VECTOR_INDEX_MISSING', '没有活动向量索引，不能编译主题页。', 409)
        snapshot = await build_public_input_snapshot(session, index=index, domain=topic.domain,
                                                     selector=selector, day=self.clock()) if index else None
        return topic, selector, index, snapshot

    async def _known_topics(self, session, domain: str) -> dict[str, str]:
        rows = (await session.scalars(select(WikiTopic).where(
            WikiTopic.domain == domain, WikiTopic.scope == 'public'))).all()
        return {row.topic_key: row.id for row in rows}

    async def compile(self, topic_id: str, *, job_id: str | None = None, attempt_token: str | None = None,
                      session_factory=None, guard=None, progress=None, actor_id: str | None = None,
                      binding: dict | None = None, request_id: str | None = None) -> dict:
        self.calls = []
        sessions = session_factory or self.database.sessions
        async with self.database.sessions() as session:
            topic, selector, index, snapshot = await self._load_context(session, topic_id)
            if snapshot is None or not snapshot['manifest']['documents']:
                raise ApplicationError('WIKI_INPUT_EMPTY', '选材范围内没有当前有效的公开原文，未创建主题页草稿。', 409)
            if len(snapshot['manifest']['documents']) > self.max_documents:
                raise ApplicationError('WIKI_INPUT_TOO_LARGE',
                                       f"选材包含 {len(snapshot['manifest']['documents'])} 份公开文档，最多 {self.max_documents} 份。", 409)
            base_revision_id = topic.active_revision_id
            if binding is not None:
                expected = {'topic_id': topic_id, 'base_revision_id': base_revision_id,
                            'index_id': index.id, 'input_hash': snapshot['input_hash'],
                            'compiler_hash': self.compiler_hash}
                if any(binding.get(key) != value for key, value in expected.items()):
                    raise ApplicationError('WIKI_INPUT_CHANGED', '主题选材、活动版本或索引已变化，请重新提交编译任务。', 409)
            reusable = await wiki_repo.find_compiled_reusable(session, topic_id, snapshot['input_hash'], self.compiler_hash)
            if reusable is not None:
                await self._record_dedupe(sessions, guard, topic, reusable, job_id=job_id,
                                          actor_id=actor_id, progress=progress)
                return self._result(topic, reusable, snapshot, [], [], reused=True, batches=[], calls=[])
            batches = plan_batches(snapshot, chunks_per_batch=self.chunks_per_batch,
                                   max_batches=self.max_batches, max_batch_chars=self.max_batch_chars)
            if not batches:
                raise ApplicationError('WIKI_INPUT_EMPTY', '选材范围内没有可编译的公开切片。', 409)
            topic_payload = {'key': topic.topic_key, 'domain': topic.domain}
            selector_terms = list(selector['topic_terms'])
            base_key = base_revision_id or 'root-v1'
            model_payload = {'topic': topic_payload, 'topic_terms': selector_terms,
                             'document_count': len(snapshot['manifest']['documents'])}
        total_steps = len(batches) + 1
        evidence_pool: list[dict] = []
        evidence_ids: dict[tuple, str] = {}
        extracted: list[dict] = []
        extraction_errors: list[dict] = []
        extraction_conflicts: list[dict] = []
        open_questions: list[str] = []
        combined_raw_claims: list[dict] = []

        async def emit(stage, done, total, checkpoint=None):
            if progress is not None:
                await progress(stage, done, total, checkpoint)

        for position, batch in enumerate(batches):
            await emit('wiki_extract', position, total_steps)
            restricted = {**snapshot, 'chunks': {item['chunk_id']: snapshot['chunks'][item['chunk_id']]
                                                 for item in batch['chunks']}}
            payload = {
                **model_payload,
                'batch': {'batch_no': batch['batch_no'], 'total_batches': len(batches)},
                'documents': self._batch_documents(batch),
            }
            value = await self._invoke('extract', batch['batch_no'], payload)
            output = self._parse_output(WikiExtractOutput, value)
            extraction_conflicts.extend(item.model_dump() for item in output.conflicts)
            for question in output.open_questions:
                if question not in open_questions:
                    open_questions.append(question)
            batch_claims_for_merge = []
            for claim in output.claims:
                raw_evidence = []
                resolved_evidence = []
                evidence_refs = []
                for evidence in claim.evidence:
                    raw = evidence.model_dump()
                    raw_evidence.append({**{key: raw[key] for key in ['chunk_id', 'quote', 'start_offset', 'end_offset']}})
                    resolved, error = resolve_evidence(restricted, raw)
                    if error:
                        extraction_errors.append({
                            'code': error, 'claim_key': claim.key, 'chunk_id': raw['chunk_id'],
                            'message': '引文无法逐字绑定到当前批次切片。',
                        })
                        raw_evidence[-1]['error'] = error
                        continue
                    marker = (resolved['chunk_id'], resolved['start_offset'], resolved['end_offset'], resolved['quote'])
                    if marker not in evidence_ids:
                        identifier = f"e-{len(evidence_pool) + 1}"
                        evidence_ids[marker] = identifier
                        evidence_pool.append({'evidence_id': identifier, **resolved})
                    resolved_evidence.append(resolved)
                    evidence_refs.append(evidence_ids[marker])
                raw_claim = {'key': claim.key, 'statement': claim.statement,
                             'conditions': list(claim.conditions), 'exceptions': list(claim.exceptions),
                             'evidence': raw_evidence}
                combined_raw_claims.append(raw_claim)
                resolved_claim = {key: raw_claim[key] for key in ['key', 'statement', 'conditions', 'exceptions']}
                resolved_claim['evidence'] = resolved_evidence
                resolved_claim['unresolved_evidence'] = [item for item in raw_evidence if 'error' in item]
                batch_claims_for_merge.append({**resolved_claim, 'evidence_ids': evidence_refs})
            extracted.append({
                'batch_no': batch['batch_no'],
                'claims': [{'key': item['key'], 'statement': item['statement'],
                            'conditions': item['conditions'], 'exceptions': item['exceptions'],
                            'evidence_ids': item['evidence_ids']} for item in batch_claims_for_merge],
                'open_questions': list(output.open_questions),
                'conflicts': [item.model_dump() for item in output.conflicts],
            })
            if extraction_errors:
                break
        await emit('wiki_extract', len(batches), total_steps)

        validation_result = None
        pre_errors: list[dict] = []
        batches_meta = [{'batch_no': batch['batch_no'], 'chunks': len(batch['chunks'])} for batch in batches]
        if extraction_errors:
            normalized = self._blocked_normalized(topic.topic_key, combined_raw_claims, open_questions, snapshot)
            validation_result = {
                'normalized': normalized, 'content_hash': content_hash(normalized),
                'errors': extraction_errors,
                'warnings': [], 'conflict_keys': [], 'status': 'blocked', 'terms': [], 'raw_claims': [],
            }
        else:
            merge_payload = {
                **model_payload,
                'extraction': extracted,
                'evidence': [{'evidence_id': item['evidence_id'], 'chunk_id': item['chunk_id'],
                              'document_id': item['document_id'], 'document_version': item['document_version'],
                              'quote': item['quote'], 'start_offset': item['start_offset'],
                              'end_offset': item['end_offset']} for item in evidence_pool],
            }
            await emit('wiki_merge', len(batches), total_steps)
            value = await self._invoke('merge', 0, merge_payload)
            merged = self._parse_output(WikiMergeOutput, value)
            pool_by_id = {item['evidence_id']: item for item in evidence_pool}
            claims = []
            for claim in merged.claims:
                evidence_items = []
                for identifier in claim.evidence_ids:
                    item = pool_by_id.get(identifier)
                    if item is None:
                        pre_errors.append({'code': 'WIKI_EVIDENCE_ID_UNKNOWN', 'claim_key': claim.key,
                                           'message': '合并阶段引用了不存在的证据编号。'})
                        continue
                    evidence_items.append({key: item[key] for key in [
                        'chunk_id', 'document_id', 'document_version', 'document_fingerprint',
                        'chunk_hash', 'quote', 'start_offset', 'end_offset', 'locator_json']})
                claims.append({'key': claim.key, 'statement': claim.statement,
                               'conditions': list(claim.conditions), 'exceptions': list(claim.exceptions),
                               'evidence': evidence_items})
            content = {'title': merged.title, 'aliases': list(merged.aliases), 'claims': claims,
                       'related_topics': list(merged.related_topics),
                       'open_questions': list(dict.fromkeys([*open_questions, *merged.open_questions]))}
            async with self.database.sessions() as session:
                known = await self._known_topics(session, topic.domain)
            declared_conflicts = extraction_conflicts + [item.model_dump() for item in merged.conflicts]
            validation_result = validate_content(snapshot, content, topic_key=topic.topic_key,
                                                 selector_terms=selector_terms,
                                                 declared_conflicts=declared_conflicts, known_topics=known)
            if pre_errors:
                validation_result['errors'] = pre_errors + validation_result['errors']
                validation_result['status'] = 'blocked'
                validation_result['terms'] = []
        await emit('wiki_validate', len(batches) + 1, total_steps)

        async def save():
            async with sessions.begin() as session:
                if guard is not None:
                    await guard(session)
                if job_id is not None:
                    from smart_cs.db.models import BackgroundJob as Job
                    job = await session.scalar(select(Job).where(Job.id == job_id).with_for_update())
                    if job is None or job.attempt_token != attempt_token or job.status != 'running' \
                            or (job.lease_until is not None and aware(job.lease_until) <= utcnow()):
                        raise ApplicationError('JOB_STOPPED', '任务已经取消或失去执行权。', 409)
                topic_row = await wiki_repo.get_topic(session, topic_id, lock=True)
                if topic_row is None:
                    raise ApplicationError('WIKI_TOPIC_NOT_FOUND', '主题页不存在。', 404)
                current_index = await wiki_repo.active_index(session)
                if current_index is None or snapshot is None or current_index.id != snapshot['index_id']:
                    raise ApplicationError('WIKI_INPUT_CHANGED', '编译期间活动索引已切换，草稿未保存。', 409)
                if topic_row.active_revision_id != base_revision_id:
                    raise ApplicationError('WIKI_ACTIVE_REVISION_CHANGED', '编译期间活动版本已变化，草稿未保存。', 409)
                current_selector = topic_selector(topic_row)
                current_snapshot = await build_public_input_snapshot(
                    session, index=current_index, domain=topic_row.domain, selector=current_selector, day=self.clock())
                if current_snapshot['input_hash'] != snapshot['input_hash']:
                    raise ApplicationError('WIKI_INPUT_CHANGED', '编译期间资料或权限发生变化，草稿未保存。', 409)
                existing = await wiki_repo.find_compiled_reusable(session, topic_id, current_snapshot['input_hash'],
                                                                  self.compiler_hash)
                if existing is not None:
                    await wiki_repo.add_event(session, topic_id=topic_id, revision_id=existing.id,
                                              actor_id=actor_id, event_type='compile_deduplicated',
                                              reason_code=existing.status, request_id=request_id,
                                              payload={'revision_id': existing.id, 'status': existing.status})
                    return existing, True
                revision_no = await wiki_repo.next_revision_no(session, topic_id)
                revision_id = uuid4().hex
                result = validation_result
                normalized = result['normalized']
                content_digest = result['content_hash']
                status = result['status']
                error_codes = [item['code'] for item in result['errors']]
                warning_codes = [item['code'] for item in result['warnings']]
                body = {
                    'topic_key': topic_row.topic_key,
                    'domain': topic_row.domain,
                    'title': normalized['title'],
                    'aliases': normalized['aliases'],
                    'claims': normalized['claims'],
                    'related_topics': normalized['related_topics'],
                    'open_questions': normalized['open_questions'],
                    'validation': {'errors': result['errors'], 'warnings': result['warnings'],
                                   'conflict_keys': result['conflict_keys']},
                    'compiler': {
                        'protocol': PROTOCOL, 'model_identity': self.model_identity,
                        'prompt_version': self.prompt.version, 'prompt_sha256': self.prompt.sha256,
                        'batches': batches_meta, 'calls': [{key: call.get(key) for key in [
                            'stage', 'batch', 'status', 'error_code', 'input_chars', 'output_chars',
                            'input_tokens', 'output_tokens', 'total_tokens', 'duration_ms']}
                            for call in self.calls],
                    },
                }
                base_key_value = base_key
                clash = await wiki_repo.find_dedupe(session, topic_id, current_snapshot['input_hash'],
                                                    self.compiler_hash, base_key_value)
                if clash is not None:
                    base_key_value = f'{base_key[:100]}:r{revision_no}'
                revision = WikiRevision(
                    id=revision_id, topic_id=topic_id, revision_no=revision_no,
                    base_revision_id=base_revision_id, base_revision_key=base_key_value,
                    revision_kind='compiled', index_id=current_index.id,
                    input_hash=current_snapshot['input_hash'], compiler_hash=self.compiler_hash,
                    content_hash=content_digest, title=normalized['title'], body_json=body,
                    input_manifest_json=current_snapshot['manifest'], status=status, job_id=job_id,
                    manual_request_id=None, request_hash=None,
                    review_note='', created_by=actor_id, created_at=utcnow(), published_at=None)
                claims_rows = normalized['claims']
                evidence_by_claim = [
                    [{key: ev[key] for key in ['chunk_id', 'document_id', 'document_version',
                                               'document_fingerprint', 'chunk_hash', 'quote',
                                               'start_offset', 'end_offset', 'locator_json']}
                     for ev in claim['evidence']]
                    for claim in claims_rows
                ]
                terms = result['terms'] if status == 'in_review' else []
                links = []
                if status == 'in_review' and normalized['related_topics']:
                    related_topics = list((await session.scalars(select(WikiTopic).where(
                        WikiTopic.domain == topic_row.domain, WikiTopic.scope == 'public',
                        WikiTopic.topic_key.in_(normalized['related_topics'])))).all())
                    by_key = {item.topic_key: item for item in related_topics}
                    links = [{'target_topic_id': by_key[key].id, 'relation': 'related'}
                             for key in normalized['related_topics'] if key in by_key and key != topic_row.topic_key]
                await wiki_repo.add_revision_graph(session, revision, claims=claims_rows,
                                                   evidence_by_claim=evidence_by_claim,
                                                   terms=terms, links=links)
                await wiki_repo.add_event(
                    session, topic_id=topic_id, revision_id=revision_id, actor_id=actor_id,
                    event_type='compile_draft_created' if status == 'in_review' else 'compile_blocked',
                    reason_code='VALIDATED' if status == 'in_review' else (error_codes[0] if error_codes else 'WIKI_BLOCKED'),
                    request_id=request_id,
                    payload={'revision_id': revision_id, 'revision_no': revision_no, 'status': status,
                             'errors': error_codes, 'warnings': warning_codes,
                             'input_hash': current_snapshot['input_hash'],
                             'compiler_hash': self.compiler_hash})
                topic_row.updated_at = utcnow()
                topic_row.lock_version += 1
                return revision, False

        revision, reused = await save()
        return self._result(topic, revision, snapshot, validation_result['errors'] if validation_result else [],
                            validation_result['warnings'] if validation_result else [], reused=reused,
                            batches=batches, calls=self.calls)

    def _blocked_normalized(self, topic_key: str, raw_claims: list[dict], open_questions: list[str], snapshot: dict) -> dict:
        claims = []
        seen_keys: dict[str, int] = {}
        for position, claim in enumerate(raw_claims):
            evidence = []
            unresolved = []
            for item in claim.get('evidence') or []:
                resolved, error = resolve_evidence(snapshot, item)
                if error:
                    unresolved.append({**item, 'error': error})
                else:
                    evidence.append(resolved)
            key = claim['key']
            seen_keys[key] = seen_keys.get(key, 0) + 1
            if seen_keys[key] > 1:
                key = f"{key[:68]}-{seen_keys[key]}"
            claims.append({'key': key, 'statement': claim['statement'],
                           'conditions': claim.get('conditions') or [], 'exceptions': claim.get('exceptions') or [],
                           'conflict_state': 'none', 'evidence': evidence, 'unresolved_evidence': unresolved,
                           'position': position})
        return {'topic_key': topic_key, 'title': topic_key, 'aliases': [], 'claims': claims,
                'related_topics': [], 'open_questions': open_questions}

    def _batch_documents(self, batch: dict) -> list[dict]:
        documents: dict[str, dict] = {}
        for item in batch['chunks']:
            document = documents.setdefault(item['document_id'], {
                'document_id': item['document_id'], 'source': item['source'], 'title': item['title'],
                'version': item['document_version'], 'source_family': item['source_family'], 'chunks': [],
            })
            document['chunks'].append({key: item[key] for key in [
                'chunk_id', 'ordinal', 'heading', 'source_page', 'anchor', 'locator', 'content']})
        return list(documents.values())

    def _result(self, topic, revision, snapshot, errors, warnings, *, reused, batches, calls):
        return {
            'topic_id': topic.id if hasattr(topic, 'id') else topic['id'],
            'revision_id': revision.id,
            'revision_no': revision.revision_no,
            'status': revision.status,
            'content_hash': revision.content_hash,
            'input_hash': revision.input_hash,
            'index_id': revision.index_id,
            'compiler_hash': self.compiler_hash,
            'reused': reused,
            'errors': errors,
            'warnings': warnings,
            'batches': len(batches),
            'model_calls': len(calls),
        }

    async def _record_dedupe(self, sessions, guard, topic, revision, *, job_id, actor_id, progress):
        try:
            async with sessions.begin() as session:
                if guard is not None:
                    await guard(session)
                if job_id is not None:
                    from smart_cs.db.models import BackgroundJob as Job
                    job = await session.scalar(select(Job).where(Job.id == job_id).with_for_update())
                    if job is not None and job.status == 'cancel_requested':
                        raise ApplicationError('JOB_STOPPED', '任务已经取消或失去执行权。', 409)
                await wiki_repo.add_event(session, topic_id=topic.id, revision_id=revision.id,
                                          actor_id=actor_id, event_type='compile_deduplicated',
                                          reason_code=revision.status, request_id=job_id,
                                          payload={'revision_id': revision.id, 'status': revision.status})
        except ApplicationError:
            raise
        except Exception:
            # A pure dedupe read does not fail the compile result because audit is best-effort here.
            pass
        if progress is not None:
            await progress('wiki_deduplicated', 1, 1)

    async def run_job(self, context, fenced, work: WikiCompileWork) -> dict:
        job = context.job
        binding = job.binding or {}
        if binding.get('topic_id') != work.topic_id:
            raise ApplicationError('WIKI_JOB_BINDING_INVALID', '任务参数与绑定主题不一致。', 409)
        guarded = None
        try:
            result = await self.compile(
                work.topic_id, job_id=job.id, attempt_token=context.token,
                session_factory=fenced.sessions, progress=context.progress, actor_id=job.user_id,
                binding=binding, request_id=job.id)
            return result
        except Exception as error:
            code = getattr(error, 'code', 'JOB_EXECUTION_FAILED')
            await self._audit_failure(job, work.topic_id, code, self.calls)
            raise

    async def _audit_failure(self, job, topic_id: str, code: str, calls: list[dict] | None = None):
        try:
            async with self.database.sessions.begin() as session:
                topic = await wiki_repo.get_topic(session, topic_id)
                if topic is None:
                    return
                existing = await wiki_repo.find_event_request(session, topic_id, 'compile_rejected', job.id)
                if existing is not None:
                    return
                event_type = 'compile_cancelled' if code in {'JOB_STOPPED', 'RUN_CANCELLED'} else 'compile_rejected'
                reason = code
                safe_calls = [{key: call.get(key) for key in [
                    'stage', 'batch', 'status', 'error_code', 'input_chars', 'output_chars',
                    'input_tokens', 'output_tokens', 'total_tokens', 'duration_ms']} for call in (calls or [])]
                await wiki_repo.add_event(session, topic_id=topic_id, revision_id=None,
                                          actor_id=job.user_id, event_type=event_type,
                                          reason_code=reason[:64], request_id=job.id,
                                          payload={'job_id': job.id, 'error_code': code[:64],
                                                   'calls': safe_calls})
        except Exception:
            pass
