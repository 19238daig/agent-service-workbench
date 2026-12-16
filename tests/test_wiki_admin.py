"""LLM Wiki admin state machine, idempotency, invalidation and rollback on SQLite."""
from __future__ import annotations

import copy
import json
import unittest
from uuid import uuid4

from pydantic import ValidationError
from sqlalchemy import select, update

from smart_cs.db.models import (
    KnowledgeDocument, RetrievalIndex, WikiClaim, WikiEvent, WikiEvidence, WikiLink, WikiRevision, WikiTerm, WikiTopic,
)
from smart_cs.schemas.errors import ApplicationError
from smart_cs.schemas.knowledge_admin import DocumentCommand
from smart_cs.schemas.wiki import WikiManualRevisionRequest, WikiPublishRequest, WikiTopicCreate, WikiWithdrawRequest
from smart_cs.services.knowledge_admin import KnowledgeAdminService
from smart_cs.services.wiki_admin import WikiAdminService
from smart_cs.services.wiki_compiler import WikiCompiler
from smart_cs.services.wiki_inputs import validate_revision_dependencies
from test_wiki_compiler import ScriptedModel, claim, extract, merge, merged_claim
from wiki_fixture import WikiFixture


class WikiAdminTests(WikiFixture, unittest.IsolatedAsyncioTestCase):
    async def setup_topic(self, body: str = '签收商品后应在七日内申请退货退款。', *,
                          key: str = 'refund.after_return', family: str = 'returns-policy'):
        document_id = await self.add_document(body, family=family)
        index = await self.build_index()
        topic = await self.create_topic(key, families=[family])
        chunks = await self.chunks(document_id)
        return {'document_id': document_id, 'index': index, 'topic': topic, 'chunk': chunks[0]}

    async def compile_valid(self, setup, *, statement: str = '签收后七日内申请退货退款。',
                            title: str = '退货签收后七日申请', aliases: list[str] | None = None,
                            key: str = 'rule', related_topics: list[str] | None = None):
        chunk = setup['chunk']
        model = ScriptedModel(
            extract(claim(key, statement, chunk.id, chunk.content)),
            merge(title, aliases or ['寄回了还没退款'],
                  [merged_claim(key, statement, ['e-1'])], related_topics=related_topics),
        )
        return await WikiCompiler(self.db, model=model, clock=self.clock).compile(setup['topic']['id'])

    async def publish_body(self, revision_id: str, active, index_id: str, *, request_id: str | None = None,
                           note: str = '已核对原文'):
        return WikiPublishRequest(
            expected_active_revision_id=active, expected_index_id=index_id,
            client_request_id=request_id or uuid4().hex, review_note=note)

    async def manual_request(self, base_revision_id: str, setup, *, statement: str = '人工修订后的断言。',
                             title: str = '人工修订标题', request_id: str | None = None,
                             quote: str | None = None, related: list[str] | None = None,
                             chunk_id: str | None = None):
        chunk = setup['chunk']
        return WikiManualRevisionRequest.model_validate({
            'base_revision_id': base_revision_id, 'client_request_id': request_id or uuid4().hex,
            'title': title, 'aliases': ['人工修订别名'],
            'claims': [{'key': 'rule', 'statement': statement, 'conditions': ['适用条件'],
                        'exceptions': ['例外条件'],
                        'evidence': [{'chunk_id': chunk_id or chunk.id, 'quote': quote or chunk.content}]}],
            'related_topics': related or [], 'open_questions': [], 'note': '人工审核',
        })

    async def test_topic_creation_validation_duplicate_and_admin_only(self):
        await self.setup_topic()
        with self.assertRaisesRegex(ApplicationError, 'WIKI_TOPIC_EXISTS'):
            await self.create_topic('refund.after_return', families=['returns-policy'])
        with self.assertRaisesRegex(ApplicationError, 'FORBIDDEN'):
            await self.admin_service.create_topic(self.customer, WikiTopicCreate.model_validate({
                'domain': 'consumer_reference', 'topic_key': 'refund.customer',
                'selector': {'source_families': ['returns-policy'], 'topic_terms': ['退货签收']}}))
        with self.assertRaises(ValidationError):
            WikiTopicCreate.model_validate({
                'domain': 'consumer_reference', 'topic_key': 'refund.broad',
                'selector': {'source_families': ['returns-policy'], 'topic_terms': ['退款']}})
        with self.assertRaises(ValidationError):
            WikiTopicCreate.model_validate({
                'domain': 'consumer_reference', 'topic_key': 'refund.extra',
                'selector': {'source_families': ['returns-policy'], 'topic_terms': ['退货签收']},
                'scope': 'support'})
        listing = await self.admin_service.list_topics(self.admin)
        self.assertEqual(listing['total'], 1)
        self.assertEqual(listing['topics'][0]['status'], 'pending')
        self.assertIn('WIKI_NOT_COMPILED', listing['topics'][0]['validity']['reasons'])

    async def test_publish_is_version_bound_idempotent_and_audited(self):
        setup = await self.setup_topic()
        compiled = await self.compile_valid(setup)
        detail = await self.admin_service.revision_detail(self.admin, compiled['revision_id'])
        self.assertEqual(detail['validation']['errors'], [])
        self.assertTrue(detail['can_publish'])
        self.assertEqual(detail['claims'][0]['evidence'][0]['quote'], setup['chunk'].content)
        self.assertEqual(detail['claims'][0]['evidence'][0]['document_version'], 'v1')
        self.assertEqual(detail['claims'][0]['evidence'][0]['document_id'], setup['document_id'])
        request = await self.publish_body(compiled['revision_id'], None, setup['index']['index_id'], request_id='pub-1')
        receipt = await self.admin_service.publish(self.admin, compiled['revision_id'], request)
        self.assertEqual(receipt['status'], 'published')
        self.assertEqual(receipt['active_revision_id'], compiled['revision_id'])
        self.assertIsNone(receipt['previous_active_revision_id'])
        replay = await self.admin_service.publish(self.admin, compiled['revision_id'], request)
        self.assertEqual(replay, receipt)
        conflict = request.model_copy(update={'review_note': '不同载荷'})
        with self.assertRaisesRegex(ApplicationError, 'WIKI_IDEMPOTENCY_CONFLICT'):
            await self.admin_service.publish(self.admin, compiled['revision_id'], conflict)
        listing = await self.admin_service.list_topics(self.admin)
        view = listing['topics'][0]
        self.assertEqual(view['status'], 'published')
        self.assertTrue(view['validity']['valid'])
        self.assertEqual(view['active_revision_id'], compiled['revision_id'])
        self.assertEqual(view['source_count'], 1)
        self.assertEqual(view['revision_count'], 1)
        self.assertIsNotNone(view['last_review_at'])
        async with self.db.sessions() as session:
            revision = await session.get(WikiRevision, compiled['revision_id'])
            self.assertEqual(revision.status, 'published')
            self.assertIsNotNone(revision.published_at)
            events = list((await session.scalars(select(WikiEvent).where(
                WikiEvent.topic_id == setup['topic']['id']))).all())
        published_events = [event for event in events if event.event_type == 'published']
        self.assertEqual(len(published_events), 1)
        self.assertEqual(published_events[0].request_id, 'pub-1')
        self.assertNotIn(setup['chunk'].content,
                         json.dumps([event.payload for event in events], ensure_ascii=False))

    async def test_publish_requires_current_active_and_index_and_rejects_conflicts(self):
        setup = await self.setup_topic('签收商品后应在七日内申请退货退款。')
        compiled = await self.compile_valid(setup)
        with self.assertRaisesRegex(ApplicationError, 'WIKI_INDEX_CHANGED'):
            await self.admin_service.publish(
                self.admin, compiled['revision_id'],
                await self.publish_body(compiled['revision_id'], None, 'wrong-index'))
        with self.assertRaisesRegex(ApplicationError, 'WIKI_ACTIVE_REVISION_CHANGED'):
            await self.admin_service.publish(
                self.admin, compiled['revision_id'],
                await self.publish_body(compiled['revision_id'], 'f' * 32, setup['index']['index_id']))
        # Blocked conflict draft cannot be published.
        conflict_model = ScriptedModel(
            extract(claim('rule', '签收后七日内申请。', setup['chunk'].id, setup['chunk'].content)),
            merge('冲突标题', ['寄回了还没退款'], [
                merged_claim('rule', '签收后七日内申请。', ['e-1']),
                merged_claim('rule', '超过七日仍可申请。', ['e-1'])]),
        )
        # Existing reusable compiled revision is returned by dedupe; create a separate topic for conflict draft.
        conflict_topic = await self.create_topic('refund.conflict', families=['returns-policy'])
        conflict_setup = {**setup, 'topic': conflict_topic}
        conflict = await WikiCompiler(self.db, model=conflict_model, clock=self.clock).compile(conflict_topic['id'])
        self.assertEqual(conflict['status'], 'blocked')
        with self.assertRaisesRegex(ApplicationError, 'WIKI_REVISION_BLOCKED'):
            await self.admin_service.publish(
                self.admin, conflict['revision_id'],
                await self.publish_body(conflict['revision_id'], None, setup['index']['index_id']))

    async def test_two_publish_requests_with_same_expected_active_only_one_succeeds(self):
        setup = await self.setup_topic()
        rev1 = await self.compile_valid(setup, statement='第一版断言：签收后七日内申请。', title='第一版')
        published = await self.admin_service.publish(
            self.admin, rev1['revision_id'],
            await self.publish_body(rev1['revision_id'], None, setup['index']['index_id']))
        self.assertEqual(published['status'], 'published')
        manual = await self.manual_request(rev1['revision_id'], setup, statement='第二版人工修订断言。')
        detail = await self.admin_service.create_manual_revision(self.admin, setup['topic']['id'], manual)
        rev2_id = detail['revision']['id']
        first = await self.admin_service.publish(
            self.admin, rev2_id,
            await self.publish_body(rev2_id, rev1['revision_id'], setup['index']['index_id'], request_id='r2-first'))
        self.assertEqual(first['active_revision_id'], rev2_id)
        with self.assertRaisesRegex(ApplicationError, 'WIKI_ACTIVE_REVISION_CHANGED'):
            await self.admin_service.publish(
                self.admin, rev2_id,
                await self.publish_body(rev2_id, rev1['revision_id'], setup['index']['index_id'],
                                        request_id='r2-second'))
        async with self.db.sessions() as session:
            first_rev = await session.get(WikiRevision, rev1['revision_id'])
            second_rev = await session.get(WikiRevision, rev2_id)
            topic = await session.get(WikiTopic, setup['topic']['id'])
        self.assertEqual(first_rev.status, 'superseded')
        self.assertEqual(second_rev.status, 'published')
        self.assertEqual(topic.active_revision_id, rev2_id)

    async def test_manual_revision_creates_new_version_idempotently_and_rejects_self_links(self):
        setup = await self.setup_topic()
        target = await self.create_topic('refund.payment_channel', families=['returns-policy'])
        base = await self.compile_valid(setup)
        request = await self.manual_request(base['revision_id'], setup, request_id='manual-1',
                                            related=['refund.payment_channel'])
        first = await self.admin_service.create_manual_revision(self.admin, setup['topic']['id'], request)
        self.assertEqual(first['revision']['revision_no'], 2)
        self.assertEqual(first['revision']['status'], 'in_review')
        self.assertEqual(first['revision']['base_revision_id'], base['revision_id'])
        self.assertEqual(first['claims'][0]['statement'], '人工修订后的断言。')
        self.assertEqual(first['links'][0]['target_topic_key'], 'refund.payment_channel')
        replay = await self.admin_service.create_manual_revision(self.admin, setup['topic']['id'], request)
        self.assertEqual(replay['revision']['id'], first['revision']['id'])
        changed = request.model_copy(update={'title': '不同标题'})
        with self.assertRaisesRegex(ApplicationError, 'WIKI_IDEMPOTENCY_CONFLICT'):
            await self.admin_service.create_manual_revision(self.admin, setup['topic']['id'], changed)
        async with self.db.sessions() as session:
            original = await session.get(WikiRevision, base['revision_id'])
            self.assertEqual(original.title, '退货签收后七日申请')
            self.assertEqual(original.revision_no, 1)
        self_link = await self.manual_request(base['revision_id'], setup, related=['refund.after_return'])
        self_link_detail = await self.admin_service.create_manual_revision(
            self.admin, setup['topic']['id'], self_link)
        self.assertEqual(self_link_detail['revision']['status'], 'blocked')
        self.assertIn('WIKI_LINK_SELF', {item['code'] for item in self_link_detail['validation']['errors']})

    async def test_manual_revision_with_invalid_quote_is_blocked_and_cannot_publish(self):
        setup = await self.setup_topic()
        base = await self.compile_valid(setup)
        request = await self.manual_request(base['revision_id'], setup, quote='原文中不存在的人工引文')
        detail = await self.admin_service.create_manual_revision(self.admin, setup['topic']['id'], request)
        self.assertEqual(detail['revision']['status'], 'blocked')
        self.assertIn('WIKI_QUOTE_NOT_FOUND', {item['code'] for item in detail['validation']['errors']})
        self.assertEqual(detail['terms'], [])
        with self.assertRaisesRegex(ApplicationError, 'WIKI_REVISION_BLOCKED'):
            await self.admin_service.publish(
                self.admin, detail['revision']['id'],
                await self.publish_body(detail['revision']['id'], None, setup['index']['index_id']))

    async def test_withdraw_is_idempotent_clears_pointer_and_blocks_reactivation(self):
        setup = await self.setup_topic()
        compiled = await self.compile_valid(setup)
        await self.admin_service.publish(
            self.admin, compiled['revision_id'],
            await self.publish_body(compiled['revision_id'], None, setup['index']['index_id']))
        request = WikiWithdrawRequest(
            expected_active_revision_id=compiled['revision_id'], client_request_id='withdraw-1',
            reason='政策复核撤回', reason_code='policy_change')
        receipt = await self.admin_service.withdraw(self.admin, setup['topic']['id'], request)
        self.assertEqual(receipt['status'], 'withdrawn')
        self.assertIsNone(receipt['active_revision_id'])
        self.assertEqual(await self.admin_service.withdraw(self.admin, setup['topic']['id'], request), receipt)
        with self.assertRaisesRegex(ApplicationError, 'WIKI_IDEMPOTENCY_CONFLICT'):
            await self.admin_service.withdraw(self.admin, setup['topic']['id'],
                                              request.model_copy(update={'reason': '不同原因'}))
        listing = await self.admin_service.list_topics(self.admin)
        self.assertEqual(listing['topics'][0]['status'], 'withdrawn')
        self.assertIsNone(listing['topics'][0]['active_revision_id'])
        with self.assertRaisesRegex(ApplicationError, 'WIKI_REVISION_WITHDRAWN'):
            await self.admin_service.publish(
                self.admin, compiled['revision_id'],
                await self.publish_body(compiled['revision_id'], None, setup['index']['index_id']))
        with self.assertRaisesRegex(ApplicationError, 'WIKI_ACTIVE_REVISION_CHANGED'):
            await self.admin_service.withdraw(
                self.admin, setup['topic']['id'],
                WikiWithdrawRequest(expected_active_revision_id=compiled['revision_id'],
                                    client_request_id='withdraw-2', reason='再次撤回'))

    async def test_rollback_reactivates_valid_history_and_rejects_tampered_content(self):
        setup = await self.setup_topic()
        rev1 = await self.compile_valid(setup, statement='第一版断言。', title='第一版')
        await self.admin_service.publish(
            self.admin, rev1['revision_id'],
            await self.publish_body(rev1['revision_id'], None, setup['index']['index_id']))
        manual = await self.manual_request(rev1['revision_id'], setup, statement='第二版人工断言。')
        detail = await self.admin_service.create_manual_revision(self.admin, setup['topic']['id'], manual)
        rev2_id = detail['revision']['id']
        await self.admin_service.publish(
            self.admin, rev2_id,
            await self.publish_body(rev2_id, rev1['revision_id'], setup['index']['index_id']))
        rollback = await self.admin_service.publish(
            self.admin, rev1['revision_id'],
            await self.publish_body(rev1['revision_id'], rev2_id, setup['index']['index_id'],
                                    request_id='rollback-1', note='回滚至第一版'))
        self.assertEqual(rollback['active_revision_id'], rev1['revision_id'])
        self.assertEqual(rollback['previous_active_revision_id'], rev2_id)
        async with self.db.sessions() as session:
            first = await session.get(WikiRevision, rev1['revision_id'])
            second = await session.get(WikiRevision, rev2_id)
            topic = await session.get(WikiTopic, setup['topic']['id'])
            events = [event.event_type for event in (await session.scalars(select(WikiEvent).where(
                WikiEvent.topic_id == setup['topic']['id']))).all()]
        self.assertEqual(first.status, 'published')
        self.assertEqual(second.status, 'superseded')
        self.assertEqual(topic.active_revision_id, rev1['revision_id'])
        self.assertIn('rolled_back', events)
        # Tampering body_json without updating content_hash must block a later activation.
        async with self.db.sessions.begin() as session:
            row = await session.get(WikiRevision, rev2_id)
            body = copy.deepcopy(row.body_json)
            body['title'] = '被篡改的标题'
            row.body_json = body
        with self.assertRaisesRegex(ApplicationError, 'WIKI_REVISION_STALE'):
            await self.admin_service.publish(
                self.admin, rev2_id,
                await self.publish_body(rev2_id, rev1['revision_id'], setup['index']['index_id']))

    async def test_content_and_evidence_tampering_are_rejected_at_publish(self):
        setup = await self.setup_topic()
        compiled = await self.compile_valid(setup)
        async with self.db.sessions.begin() as session:
            evidence = await session.scalar(select(WikiEvidence))
            evidence.quote = '被篡改的引文'
        with self.assertRaisesRegex(ApplicationError, 'WIKI_CONTENT_HASH_MISMATCH'):
            await self.admin_service.publish(
                self.admin, compiled['revision_id'],
                await self.publish_body(compiled['revision_id'], None, setup['index']['index_id']))

    async def test_source_withdrawal_marks_topic_stale_and_blocks_publish_without_worker(self):
        setup = await self.setup_topic()
        compiled = await self.compile_valid(setup)
        await self.admin_service.publish(
            self.admin, compiled['revision_id'],
            await self.publish_body(compiled['revision_id'], None, setup['index']['index_id']))
        async with self.db.sessions() as session:
            document = await session.get(KnowledgeDocument, setup['document_id'])
            command = DocumentCommand(content_hash=document.content_hash, version=document.version)
        await KnowledgeAdminService(self.db, self.root).change(self.admin, setup['document_id'], command, False)
        async with self.db.sessions() as session:
            revision = await session.get(WikiRevision, compiled['revision_id'])
            self.assertEqual(revision.status, 'stale')
            events = [event.event_type for event in (await session.scalars(select(WikiEvent).where(
                WikiEvent.topic_id == setup['topic']['id']))).all()]
            self.assertIn('stale_marked', events)
            topic = await session.get(WikiTopic, setup['topic']['id'])
            active_index = await session.scalar(select(RetrievalIndex).where(RetrievalIndex.active.is_(True)))
            dependency = await validate_revision_dependencies(session, revision, topic, index=active_index, day=self.day)
        self.assertFalse(dependency['valid'])
        self.assertIn('WIKI_INPUT_CHANGED', dependency['reasons'])
        listing = await self.admin_service.list_topics(self.admin)
        self.assertEqual(listing['topics'][0]['status'], 'stale')
        self.assertFalse(listing['topics'][0]['validity']['valid'])
        with self.assertRaisesRegex(ApplicationError, 'WIKI_REVISION_STALE'):
            await self.admin_service.publish(
                self.admin, compiled['revision_id'],
                await self.publish_body(compiled['revision_id'], compiled['revision_id'], setup['index']['index_id']))

    async def test_index_switch_marks_topic_stale(self):
        setup = await self.setup_topic()
        compiled = await self.compile_valid(setup)
        await self.admin_service.publish(
            self.admin, compiled['revision_id'],
            await self.publish_body(compiled['revision_id'], None, setup['index']['index_id']))
        await self.add_document('另一份资料说明发票开具方式。', family='invoice-policy', title='发票资料')
        index2 = await self.build_index(activate=False)
        self.assertNotEqual(index2['index_id'], setup['index']['index_id'])
        await KnowledgeAdminService(self.db, self.root, self.adapter).activate(
            self.admin, index2['index_id'], setup['index']['index_id'])
        async with self.db.sessions() as session:
            revision = await session.get(WikiRevision, compiled['revision_id'])
            self.assertEqual(revision.status, 'stale')
        listing = await self.admin_service.list_topics(self.admin)
        view = listing['topics'][0]
        self.assertEqual(view['status'], 'stale')
        self.assertFalse(view['validity']['valid'])
        self.assertIn('WIKI_INDEX_CHANGED', view['validity']['reasons'])
        self.assertIn('invoice-policy', view['unclassified_source_families'])
        self.assertIn('WIKI_UNCLASSIFIED_SOURCES', view['pending_reasons'])

    async def test_revision_detail_exposes_diff_and_list_paginates_filters(self):
        setup = await self.setup_topic()
        base = await self.compile_valid(setup, statement='第一版断言。', title='第一版', aliases=['寄回了还没退款'])
        manual = await self.manual_request(base['revision_id'], setup, statement='第二版断言。', title='第二版')
        created = await self.admin_service.create_manual_revision(self.admin, setup['topic']['id'], manual)
        diff = created['diff']
        self.assertEqual(diff['base_revision_id'], base['revision_id'])
        self.assertTrue(diff['title']['changed'])
        self.assertEqual(diff['claims'][0]['change'], 'changed')
        self.assertEqual(diff['claims'][0]['before'], '第一版断言。')
        self.assertEqual(diff['claims'][0]['after'], '第二版断言。')
        self.assertEqual(created['body']['aliases'], ['人工修订别名'])
        await self.create_topic('refund.payment_channel', families=['returns-policy'])
        page = await self.admin_service.list_topics(self.admin, limit=1, offset=0)
        self.assertEqual(page['total'], 2)
        self.assertEqual(len(page['topics']), 1)
        self.assertTrue(page['has_more'])
        filtered = await self.admin_service.list_topics(self.admin, status='in_review')
        self.assertEqual({item['topic_key'] for item in filtered['topics']}, {'refund.after_return'})
        domain_filtered = await self.admin_service.list_topics(self.admin, domain='helpdesk_reference')
        self.assertEqual(domain_filtered['total'], 0)
        with self.assertRaisesRegex(ApplicationError, 'FORBIDDEN'):
            await self.admin_service.list_topics(self.customer)
        with self.assertRaisesRegex(ApplicationError, 'WIKI_REVISION_NOT_FOUND'):
            await self.admin_service.revision_detail(self.admin, '0' * 32)
