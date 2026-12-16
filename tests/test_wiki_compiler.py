"""LLM Wiki compiler contracts using scripted models and disposable SQLite."""
from __future__ import annotations

import json
import unittest
from types import SimpleNamespace
from uuid import uuid4

from sqlalchemy import select

from smart_cs.background.service import JobService
from smart_cs.background.runtime import Worker
from unittest.mock import patch
from smart_cs.db.models import (
    BackgroundJob, WikiClaim, WikiEvent, WikiEvidence, WikiRevision, WikiTerm, WikiTopic,
)
from smart_cs.schemas.errors import ApplicationError
from smart_cs.schemas.jobs import JobRequest
from smart_cs.services.wiki_compiler import WikiCompiler, compiler_fingerprint
from wiki_fixture import WikiFixture


class ScriptedModel:
    def __init__(self, *responses, hook=None):
        self.responses = list(responses)
        self.calls = []
        self.hook = hook

    async def ainvoke(self, messages):
        self.calls.append(messages)
        if self.hook is not None:
            await self.hook(len(self.calls), messages)
        if not self.responses:
            raise AssertionError('Unexpected compiler model call')
        item = self.responses.pop(0)
        if isinstance(item, Exception):
            raise item
        content = json.dumps(item, ensure_ascii=False) if isinstance(item, dict) else item
        return SimpleNamespace(
            content=content,
            response_metadata={'finish_reason': 'stop',
                               'token_usage': {'prompt_tokens': 21, 'completion_tokens': 7, 'total_tokens': 28}},
            usage_metadata={'input_tokens': 21, 'output_tokens': 7, 'total_tokens': 28},
        )


def evidence(chunk_id: str, quote: str, start: int | None = None, end: int | None = None) -> dict:
    item = {'chunk_id': chunk_id, 'quote': quote}
    if start is not None:
        item.update(start_offset=start, end_offset=end)
    return item


def claim(key: str, statement: str, chunk_id: str, quote: str, start: int | None = None,
          end: int | None = None, conditions: list[str] | None = None,
          exceptions: list[str] | None = None) -> dict:
    return {'key': key, 'statement': statement, 'conditions': conditions or [],
            'exceptions': exceptions or [], 'evidence': [evidence(chunk_id, quote, start, end)]}


def extract(*claims: dict, open_questions: list[str] | None = None, conflicts: list[dict] | None = None) -> dict:
    return {'claims': list(claims), 'open_questions': open_questions or [], 'conflicts': conflicts or []}


def merge(title: str, aliases: list[str], claims: list[dict], related_topics: list[str] | None = None,
          open_questions: list[str] | None = None, conflicts: list[dict] | None = None) -> dict:
    return {'title': title, 'aliases': aliases, 'claims': claims,
            'related_topics': related_topics or [], 'open_questions': open_questions or [],
            'conflicts': conflicts or []}


def merged_claim(key: str, statement: str, evidence_ids: list[str], conditions: list[str] | None = None,
                 exceptions: list[str] | None = None) -> dict:
    return {'key': key, 'statement': statement, 'conditions': conditions or [],
            'exceptions': exceptions or [], 'evidence_ids': evidence_ids}


class WikiCompilerTests(WikiFixture, unittest.IsolatedAsyncioTestCase):
    async def prepare(self, body: str, *, topic_key: str = 'refund.after_return',
                      families: list[str] | None = None, terms: list[str] | None = None,
                      max_chars: int = 1000):
        document_id = await self.add_document(body, family=(families or ['returns-policy'])[0])
        index = await self.build_index()
        topic = await self.create_topic(topic_key, families=families or ['returns-policy'], terms=terms)
        chunks = await self.chunks(document_id)
        return {'document_id': document_id, 'index': index, 'topic': topic, 'chunks': chunks}

    async def test_valid_compile_creates_traceable_in_review_draft_without_publishing(self):
        setup = await self.prepare('签收商品后应在七日内申请退货退款。')
        chunk = setup['chunks'][0]
        quote = chunk.content
        model = ScriptedModel(
            extract(claim('period', '签收商品后应在七日内申请退货退款。', chunk.id, quote,
                          conditions=['七日无理由退货'])),
            merge('退货签收后七日申请', ['寄回了还没退款', '退货签收后钱没到'],
                  [merged_claim('period', '签收商品后应在七日内申请退货退款。', ['e-1'],
                                conditions=['七日无理由退货'])]),
        )
        compiler = WikiCompiler(self.db, model=model, clock=self.clock)
        result = await compiler.compile(setup['topic']['id'])
        self.assertEqual(result['status'], 'in_review')
        self.assertFalse(result['reused'])
        self.assertEqual(result['model_calls'], 2)
        self.assertEqual(len(model.calls), 2)
        self.assertEqual(result['errors'], [])
        async with self.db.sessions() as session:
            revision = await session.get(WikiRevision, result['revision_id'])
            self.assertEqual(revision.status, 'in_review')
            self.assertEqual(revision.revision_kind, 'compiled')
            self.assertEqual(revision.index_id, setup['index']['index_id'])
            self.assertEqual(revision.input_hash, result['input_hash'])
            self.assertEqual(revision.compiler_hash, compiler.compiler_hash)
            self.assertIsNone(revision.published_at)
            self.assertEqual(revision.input_manifest_json['document_count'], 1)
            topic = await session.get(WikiTopic, setup['topic']['id'])
            self.assertIsNone(topic.active_revision_id)
            claims = list((await session.scalars(select(WikiClaim).where(
                WikiClaim.revision_id == revision.id))).all())
            evidences = list((await session.scalars(select(WikiEvidence).where(
                WikiEvidence.claim_id == claims[0].id))).all())
            terms = list((await session.scalars(select(WikiTerm).where(
                WikiTerm.revision_id == revision.id))).all())
            events = list((await session.scalars(select(WikiEvent).where(
                WikiEvent.topic_id == topic.id))).all())
        self.assertEqual(len(claims), 1)
        self.assertEqual(len(evidences), 1)
        self.assertEqual(evidences[0].chunk_id, chunk.id)
        self.assertEqual(evidences[0].document_id, setup['document_id'])
        self.assertEqual(evidences[0].quote, quote)
        self.assertEqual(chunk.content[evidences[0].start_offset:evidences[0].end_offset], quote)
        self.assertEqual(evidences[0].document_version, 'v1')
        self.assertEqual(evidences[0].chunk_hash, chunk.content_hash)
        self.assertEqual(len(evidences[0].document_fingerprint), 64)
        normalized_terms = {term.normalized_term: term.term_type for term in terms}
        self.assertEqual(normalized_terms.get('寄回了还没退款'), 'alias')
        self.assertEqual(normalized_terms.get('退货签收'), 'term')
        self.assertIn('compile_draft_created', {event.event_type for event in events})
        self.assertNotIn(quote, json.dumps([event.payload for event in events], ensure_ascii=False))

    async def test_same_input_and_compiler_reuses_existing_revision_without_model_call(self):
        setup = await self.prepare('签收商品后应在七日内申请退货退款。')
        chunk = setup['chunks'][0]
        first_model = ScriptedModel(
            extract(claim('period', '签收后七日内申请。', chunk.id, chunk.content)),
            merge('退货规则', ['寄回了还没退款'],
                  [merged_claim('period', '签收后七日内申请。', ['e-1'])]),
        )
        first = await WikiCompiler(self.db, model=first_model, clock=self.clock).compile(setup['topic']['id'])
        failing_model = ScriptedModel()
        second = await WikiCompiler(self.db, model=failing_model, clock=self.clock).compile(setup['topic']['id'])
        self.assertTrue(second['reused'])
        self.assertEqual(second['revision_id'], first['revision_id'])
        self.assertEqual(failing_model.calls, [])
        self.assertEqual(await self.count(WikiRevision), 1)

    async def test_invalid_json_creates_no_draft(self):
        setup = await self.prepare('签收商品后应在七日内申请退货退款。')
        model = ScriptedModel('this is not json')
        with self.assertRaisesRegex(ApplicationError, 'WIKI_INVALID_OUTPUT'):
            await WikiCompiler(self.db, model=model, clock=self.clock).compile(setup['topic']['id'])
        self.assertEqual(await self.count(WikiRevision), 0)

    async def test_fake_chunk_and_missing_quote_create_blocked_draft_without_terms(self):
        setup = await self.prepare('签收商品后应在七日内申请退货退款。')
        chunk = setup['chunks'][0]
        for claim_payload, code in [
            (claim('fake', '虚构切片断言。', 'missing-chunk-xyz', '不存在的原文'), 'WIKI_EVIDENCE_NOT_IN_INPUT'),
            (claim('missing', '无原文依据的断言。', chunk.id, '原文中不存在这句话'), 'WIKI_QUOTE_NOT_FOUND'),
        ]:
            with self.subTest(code=code):
                model = ScriptedModel(extract(claim_payload))
                result = await WikiCompiler(self.db, model=model, clock=self.clock).compile(setup['topic']['id'])
                self.assertEqual(result['status'], 'blocked')
                self.assertIn(code, {item['code'] for item in result['errors']})
                self.assertEqual(len(model.calls), 1)
                async with self.db.sessions() as session:
                    revision = await session.get(WikiRevision, result['revision_id'])
                    self.assertEqual(revision.status, 'blocked')
                    events = list((await session.scalars(select(WikiEvent).where(
                        WikiEvent.revision_id == revision.id))).all())
                self.assertTrue(any(event.event_type == 'compile_blocked' for event in events))
                # A second blocked attempt with new evidence errors creates a new revision because input/compiler still same
                # but existing blocked is reused; remove it for the next subtest isolation.
                async with self.db.sessions.begin() as session:
                    from sqlalchemy import delete
                    from smart_cs.db.models import WikiEvidence, WikiClaim, WikiLink
                    for model_cls in [WikiEvent, WikiLink, WikiTerm, WikiEvidence, WikiClaim, WikiRevision]:
                        await session.execute(delete(model_cls))
        self.assertEqual(await self.count(WikiTerm), 0)

    async def test_cross_document_misbinding_is_blocked(self):
        doc1 = await self.add_document('第一份资料要求签收后七日内申请。', family='family-a')
        doc2 = await self.add_document('第二份资料说明退款原路退回。', family='family-b')
        await self.build_index()
        topic = await self.create_topic('refund.cross', families=['family-a', 'family-b'])
        chunks1 = await self.chunks(doc1)
        chunks2 = await self.chunks(doc2)
        # One batch contains both documents; model binds quote from doc2 to doc1's chunk id.
        model = ScriptedModel(extract(claim('bound', '跨文档断言。', chunks1[0].id, chunks2[0].content)))
        result = await WikiCompiler(self.db, model=model, clock=self.clock).compile(topic['id'])
        self.assertEqual(result['status'], 'blocked')
        self.assertIn('WIKI_QUOTE_NOT_FOUND', {item['code'] for item in result['errors']})

    async def test_repeated_quote_requires_explicit_offsets(self):
        body = '同一句重复出现。另一句说明。同一句重复出现。'
        setup = await self.prepare(body)
        chunk = setup['chunks'][0]
        quote = '同一句重复出现。'
        first = chunk.content.find(quote)
        second = chunk.content.find(quote, first + 1)
        self.assertGreaterEqual(second, 0)
        ambiguous_model = ScriptedModel(extract(claim('repeat', '重复原文断言。', chunk.id, quote)))
        ambiguous = await WikiCompiler(self.db, model=ambiguous_model, clock=self.clock).compile(setup['topic']['id'])
        self.assertEqual(ambiguous['status'], 'blocked')
        self.assertIn('WIKI_QUOTE_AMBIGUOUS', {item['code'] for item in ambiguous['errors']})
        # Clear the blocked revision to avoid dedupe reuse for the explicit-offset compile.
        async with self.db.sessions.begin() as session:
            from sqlalchemy import delete
            from smart_cs.db.models import WikiLink
            for model_cls in [WikiEvent, WikiLink, WikiTerm, WikiEvidence, WikiClaim, WikiRevision]:
                await session.execute(delete(model_cls))
        valid_model = ScriptedModel(
            extract(claim('repeat', '重复原文断言。', chunk.id, quote, second, second + len(quote))),
            merge('重复原文主题', ['寄回了还没退款'],
                  [merged_claim('repeat', '重复原文断言。', ['e-1'])]),
        )
        valid = await WikiCompiler(self.db, model=valid_model, clock=self.clock).compile(setup['topic']['id'])
        self.assertEqual(valid['status'], 'in_review')
        async with self.db.sessions() as session:
            evidence_row = await session.scalar(select(WikiEvidence))
            self.assertEqual((evidence_row.start_offset, evidence_row.end_offset), (second, second + len(quote)))

    async def test_negation_reversal_is_flagged_for_manual_review_and_never_auto_published(self):
        setup = await self.prepare('签收后应在七日内申请退货退款。')
        chunk = setup['chunks'][0]
        model = ScriptedModel(
            extract(claim('negated', '签收后无需在七日内申请退货退款。', chunk.id, chunk.content)),
            merge('否定语义主题', ['寄回了还没退款'],
                  [merged_claim('negated', '签收后无需在七日内申请退货退款。', ['e-1'])]),
        )
        result = await WikiCompiler(self.db, model=model, clock=self.clock).compile(setup['topic']['id'])
        self.assertEqual(result['status'], 'in_review')
        self.assertIn('WIKI_NEGATION_REVIEW_REQUIRED', {item['code'] for item in result['warnings']})
        async with self.db.sessions() as session:
            revision = await session.get(WikiRevision, result['revision_id'])
            self.assertNotEqual(revision.status, 'published')
            topic = await session.get(WikiTopic, setup['topic']['id'])
            self.assertIsNone(topic.active_revision_id)

    async def test_claim_without_evidence_is_rejected_by_strict_schema(self):
        setup = await self.prepare('签收商品后应在七日内申请退货退款。')
        payload = {'claims': [{'key': 'empty', 'statement': '无引文断言。', 'conditions': [],
                               'exceptions': [], 'evidence': []}],
                   'open_questions': [], 'conflicts': []}
        model = ScriptedModel(payload)
        with self.assertRaisesRegex(ApplicationError, 'WIKI_INVALID_OUTPUT'):
            await WikiCompiler(self.db, model=model, clock=self.clock).compile(setup['topic']['id'])
        self.assertEqual(await self.count(WikiRevision), 0)

    async def test_conflict_output_blocks_publication_state(self):
        setup = await self.prepare('签收商品后应在七日内申请退货退款。')
        chunk = setup['chunks'][0]
        model = ScriptedModel(
            extract(claim('rule', '签收后七日内可申请退货。', chunk.id, chunk.content)),
            merge('冲突主题', ['寄回了还没退款'], [
                merged_claim('rule', '签收后七日内可申请退货。', ['e-1']),
                merged_claim('rule', '签收后超过七日仍可无条件退货。', ['e-1']),
            ]),
        )
        result = await WikiCompiler(self.db, model=model, clock=self.clock).compile(setup['topic']['id'])
        self.assertEqual(result['status'], 'blocked')
        self.assertIn('WIKI_CONFLICT_UNRESOLVED', {item['code'] for item in result['errors']})
        async with self.db.sessions() as session:
            claim_row = await session.scalar(select(WikiClaim))
            self.assertEqual(claim_row.conflict_state, 'conflict')

    async def test_over_budget_fails_before_any_model_call_or_draft(self):
        setup = await self.prepare('签收商品后应在七日内申请退货退款。' * 5)
        model = ScriptedModel()
        compiler = WikiCompiler(self.db, model=model, clock=self.clock, max_batch_chars=10)
        with self.assertRaisesRegex(ApplicationError, 'WIKI_BUDGET_EXCEEDED'):
            await compiler.compile(setup['topic']['id'])
        self.assertEqual(model.calls, [])
        self.assertEqual(await self.count(WikiRevision), 0)

    async def test_cancellation_during_progress_leaves_no_draft(self):
        setup = await self.prepare('签收商品后应在七日内申请退货退款。')
        chunk = setup['chunks'][0]
        model = ScriptedModel(extract(claim('rule', '七日内申请。', chunk.id, chunk.content)))

        async def progress(stage, done, total, checkpoint=None):
            if stage == 'wiki_merge':
                raise ApplicationError('JOB_STOPPED', '任务已取消。', 409)

        compiler = WikiCompiler(self.db, model=model, clock=self.clock)
        with self.assertRaisesRegex(ApplicationError, 'JOB_STOPPED'):
            await compiler.compile(setup['topic']['id'], progress=progress)
        self.assertEqual(await self.count(WikiRevision), 0)
        self.assertEqual(len(model.calls), 1)

    async def test_input_change_during_model_call_prevents_stale_draft(self):
        setup = await self.prepare('签收商品后应在七日内申请退货退款。')
        chunk = setup['chunks'][0]
        doc_id = setup['document_id']

        async def hook(call_number, messages):
            if call_number == 1:
                await self.set_document_status(doc_id, 'withdrawn')

        model = ScriptedModel(
            extract(claim('rule', '七日内申请。', chunk.id, chunk.content)),
            merge('主题', ['寄回了还没退款'], [merged_claim('rule', '七日内申请。', ['e-1'])]),
            hook=hook,
        )
        with self.assertRaisesRegex(ApplicationError, 'WIKI_INPUT_CHANGED'):
            await WikiCompiler(self.db, model=model, clock=self.clock).compile(setup['topic']['id'])
        self.assertEqual(await self.count(WikiRevision), 0)

    async def test_fenced_guard_failure_rolls_back_draft(self):
        setup = await self.prepare('签收商品后应在七日内申请退货退款。')
        chunk = setup['chunks'][0]
        model = ScriptedModel(
            extract(claim('rule', '七日内申请。', chunk.id, chunk.content)),
            merge('主题', ['寄回了还没退款'], [merged_claim('rule', '七日内申请。', ['e-1'])]),
        )

        async def guard(session):
            raise ApplicationError('JOB_STOPPED', '任务失去执行权。', 409)

        with self.assertRaisesRegex(ApplicationError, 'JOB_STOPPED'):
            await WikiCompiler(self.db, model=model, clock=self.clock).compile(
                setup['topic']['id'], guard=guard)
        self.assertEqual(await self.count(WikiRevision), 0)

    async def test_job_service_binds_topic_index_input_and_compiler_hash(self):
        setup = await self.prepare('签收商品后应在七日内申请退货退款。')
        chunk = setup['chunks'][0]
        jobs = JobService(self.db, self.root)
        job = await jobs.submit(self.admin, JobRequest.model_validate({
            'idempotency_key': uuid4().hex,
            'work': {'kind': 'wiki_compile', 'topic_id': setup['topic']['id']},
        }))
        self.assertEqual(job['kind'], 'wiki_compile')
        self.assertEqual(set(job['binding']), {'topic_id', 'base_revision_id', 'index_id', 'input_hash', 'compiler_hash'})
        self.assertEqual(job['binding']['index_id'], setup['index']['index_id'])
        self.assertEqual(job['binding']['compiler_hash'], compiler_fingerprint())
        self.assertIsNone(job['binding']['base_revision_id'])
        async with self.db.sessions.begin() as session:
            row = await session.get(BackgroundJob, job['id'])
            row.status = 'running'
            row.attempt_token = 'a' * 32
        model = ScriptedModel(
            extract(claim('rule', '七日内申请。', chunk.id, chunk.content)),
            merge('主题', ['寄回了还没退款'], [merged_claim('rule', '七日内申请。', ['e-1'])]),
        )
        result = await WikiCompiler(self.db, model=model, clock=self.clock).compile(
            setup['topic']['id'], job_id=job['id'], attempt_token='a' * 32,
            session_factory=self.db.sessions, binding=job['binding'], actor_id='wiki-admin',
            request_id=job['id'])
        self.assertEqual(result['status'], 'in_review')
        async with self.db.sessions() as session:
            revision = await session.get(WikiRevision, result['revision_id'])
            self.assertEqual(revision.job_id, job['id'])
            self.assertEqual(revision.input_hash, job['binding']['input_hash'])
        tampered = dict(job['binding'], input_hash='0' * 64)
        with self.assertRaisesRegex(ApplicationError, 'WIKI_INPUT_CHANGED'):
            await WikiCompiler(self.db, model=ScriptedModel(), clock=self.clock).compile(
                setup['topic']['id'], binding=tampered)

    async def test_worker_wiki_compile_branch_runs_scripted_model_with_fenced_draft(self):
        if self.db.engine.dialect.name != 'postgresql':
            self.skipTest('Worker execution requires isolated PostgreSQL session locks')
        setup = await self.prepare('签收商品后应在七日内申请退货退款。')
        chunk = setup['chunks'][0]
        jobs = JobService(self.db, self.root)
        job = await jobs.submit(self.admin, JobRequest.model_validate({
            'idempotency_key': uuid4().hex,
            'work': {'kind': 'wiki_compile', 'topic_id': setup['topic']['id']},
        }))
        model = ScriptedModel(
            extract(claim('rule', '七日内申请。', chunk.id, chunk.content)),
            merge('主题', ['寄回了还没退款'], [merged_claim('rule', '七日内申请。', ['e-1'])]),
        )
        with patch.object(WikiCompiler, 'model', lambda self_compiler: model):
            outcome = await Worker(self.db).run(job['id'])
        self.assertEqual(outcome['status'], 'succeeded')
        current = await jobs.get(self.admin, job['id'])
        self.assertEqual(current['result']['status'], 'in_review')
        async with self.db.sessions() as session:
            revision = await session.get(WikiRevision, current['result']['revision_id'])
            self.assertEqual(revision.job_id, job['id'])
            self.assertEqual(revision.status, 'in_review')
            topic = await session.get(WikiTopic, setup['topic']['id'])
            self.assertIsNone(topic.active_revision_id)
