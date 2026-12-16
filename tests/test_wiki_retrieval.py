"""LLM Wiki retrieval: config, alias matching, merge, revalidation and off/shadow/augment."""
from __future__ import annotations

import os
import unittest
from datetime import date
from types import SimpleNamespace
from unittest.mock import patch

from sqlalchemy import event, select

from smart_cs.db.models import (
    KnowledgeChunk, KnowledgeDocument, KnowledgeIngestion, RetrievalIndexDocument,
    WikiRevision, WikiTopic,
)
from smart_cs.memory.bge_memory import BGEKnowledgeMemory
from smart_cs.retrieval.dense import DenseRetriever
from smart_cs.retrieval.wiki import (
    WikiAugmentor, WikiConfig, WikiFallback, WikiIndexChanged, contains_phrase, emit_wiki_metric,
    match_terms, merge_candidates, ordered_topic_chunks, record_backend_skip, wiki_budget,
)
from smart_cs.schemas.errors import ApplicationError
from smart_cs.schemas.wiki import WikiPublishRequest, normalize_term
from smart_cs.services.wiki_admin import WikiAdminService
from smart_cs.services.wiki_compiler import WikiCompiler
from test_wiki_compiler import ScriptedModel, claim, extract, merge, merged_claim
from wiki_fixture import WikiFixture


def simple_doc(identifier: str, content: str = '', score: float = 0.5) -> dict:
    return {'id': identifier, 'content': content, 'source': 'fixture.txt', 'score': score,
            'metadata': {'document_id': 'doc-' + identifier, 'version': 'v1',
                         'heading': '', 'index_id': 'fixture'}}


class WikiConfigAndAlgorithmTests(unittest.TestCase):
    def tearDown(self):
        for key in ['RAG_WIKI_MODE', 'RAG_WIKI_MAX_TOPICS', 'RAG_WIKI_MAX_EXTRA_CHUNKS', 'RAG_WIKI_TIMEOUT_MS']:
            os.environ.pop(key, None)

    def test_default_off_and_strict_environment_bounds(self):
        with patch.dict(os.environ, {}, clear=False):
            for key in ['RAG_WIKI_MODE', 'RAG_WIKI_MAX_TOPICS', 'RAG_WIKI_MAX_EXTRA_CHUNKS', 'RAG_WIKI_TIMEOUT_MS']:
                os.environ.pop(key, None)
            config = WikiConfig.from_env()
            self.assertEqual((config.mode, config.max_topics, config.max_extra_chunks, config.timeout_ms),
                             ('off', 2, 4, 120))
        with patch.dict(os.environ, {'RAG_WIKI_MODE': 'shadow', 'RAG_WIKI_MAX_TOPICS': '1',
                                     'RAG_WIKI_MAX_EXTRA_CHUNKS': '0', 'RAG_WIKI_TIMEOUT_MS': '250'}):
            config = WikiConfig.from_env()
            self.assertEqual((config.mode, config.max_topics, config.max_extra_chunks, config.timeout_ms),
                             ('shadow', 1, 0, 250))
        for env in [{'RAG_WIKI_MODE': 'on'}, {'RAG_WIKI_MODE': 'augment', 'RAG_WIKI_MAX_TOPICS': '9'},
                    {'RAG_WIKI_MODE': 'augment', 'RAG_WIKI_MAX_EXTRA_CHUNKS': '-1'},
                    {'RAG_WIKI_MODE': 'augment', 'RAG_WIKI_TIMEOUT_MS': '1'},
                    {'RAG_WIKI_MODE': 'augment', 'RAG_WIKI_TIMEOUT_MS': 'abc'}]:
            with self.subTest(env=env), patch.dict(os.environ, env):
                with self.assertRaisesRegex(ApplicationError, 'WIKI_CONFIG_INVALID'):
                    WikiConfig.from_env()

    def test_normalization_fullwidth_casefold_whitespace_and_broad_word_rejection(self):
        self.assertEqual(normalize_term('  ＥＭＡＩＬ   提醒  '), 'email 提醒')
        self.assertEqual(normalize_term('REFUND\tFlow'), 'refund flow')
        self.assertTrue(contains_phrase(normalize_term('退货签收后钱没到'), '退货签收'))
        self.assertFalse(contains_phrase('我要退款', '退款'))
        self.assertFalse(contains_phrase('refunded order', 'refund'))
        self.assertTrue(contains_phrase('refund flow policy', 'refund flow'))
        self.assertFalse(contains_phrase('x', 'ab'))

    def test_matching_orders_longest_phrase_then_topic_key(self):
        rows = [
            (SimpleNamespace(normalized_term='退货签收', term_type='term'),
             SimpleNamespace(id='t2', topic_key='refund.b', domain='consumer_reference'),
             SimpleNamespace(id='r2')),
            (SimpleNamespace(normalized_term='退货签收后钱没到', term_type='alias'),
             SimpleNamespace(id='t2', topic_key='refund.b', domain='consumer_reference'),
             SimpleNamespace(id='r2')),
            (SimpleNamespace(normalized_term='钱没到', term_type='alias'),
             SimpleNamespace(id='t1', topic_key='refund.a', domain='consumer_reference'),
             SimpleNamespace(id='r1')),
        ]
        matched = match_terms(rows, normalize_term('退货签收后钱没到怎么办'))
        self.assertEqual([item['topic_id'] for item in matched], ['t2', 't1'])
        self.assertEqual(matched[0]['best_length'], len('退货签收后钱没到'))
        self.assertEqual(matched[0]['matched_terms'], ['退货签收后钱没到', '退货签收'])

    def test_budget_is_capped_and_disabled_below_k_five(self):
        self.assertEqual(wiki_budget(4, 4), 0)
        self.assertEqual(wiki_budget(5, 4), 1)
        self.assertEqual(wiki_budget(10, 4), 2)
        self.assertEqual(wiki_budget(20, 4), 4)
        self.assertEqual(wiki_budget(50, 4), 4)
        self.assertEqual(wiki_budget(20, 2), 2)
        self.assertEqual(wiki_budget(20, 0), 0)

    def test_ordered_topic_chunks_prefers_distinct_claims(self):
        claims = [
            {'evidence': [{'chunk_id': 'c1'}, {'chunk_id': 'c2'}]},
            {'evidence': [{'chunk_id': 'c3'}]},
        ]
        documents = {key: {'id': key} for key in ['c1', 'c2', 'c3']}
        self.assertEqual(ordered_topic_chunks(claims, documents), ['c1', 'c3', 'c2'])

    def test_merge_replaces_base_tail_round_robin_and_deduplicates(self):
        base = [simple_doc(f'b{i}') for i in range(20)]
        topics = [[simple_doc('a1'), simple_doc('a2'), simple_doc('a3')],
                  [simple_doc('c1'), simple_doc('c2')]]
        merged = merge_candidates(base, topics, K=20, budget=4)
        self.assertEqual([doc['id'] for doc in merged['extras']], ['a1', 'c1', 'a2', 'c2'])
        ids = [doc['id'] for doc in merged['documents']]
        self.assertEqual(ids[:16], [f'b{i}' for i in range(16)])
        self.assertEqual(ids[16:20], ['a1', 'c1', 'a2', 'c2'])
        self.assertEqual([doc['id'] for doc in merged['replaced']], ['b16', 'b17', 'b18', 'b19'])
        self.assertEqual(len(ids), 20)
        # Existing base chunk is never added twice.
        duplicate_base = [simple_doc('a1')] + base[:19]
        deduped = merge_candidates(duplicate_base, topics, K=20, budget=2)
        self.assertEqual([doc['id'] for doc in deduped['extras']], ['a2', 'c1'])
        self.assertNotIn('a1', [doc['id'] for doc in deduped['extras']])
        # Short base is topped up only to K.
        short = merge_candidates([simple_doc('b0')], topics, K=3, budget=4)
        self.assertEqual([doc['id'] for doc in short['documents']], ['b0', 'a1', 'c1'])
        # K below five never replaces.
        no_budget = merge_candidates(base, topics, K=4, budget=wiki_budget(4, 4))
        self.assertEqual(no_budget['documents'], base)
        # Base longer than K preserves trailing candidates while replacing K tail.
        long_base = [simple_doc(f'b{i}') for i in range(30)]
        long_merged = merge_candidates(long_base, topics, K=20, budget=2)
        self.assertEqual(len(long_merged['documents']), 30)
        self.assertEqual([doc['id'] for doc in long_merged['documents']][18:20], ['a1', 'c1'])
        self.assertEqual([doc['id'] for doc in long_merged['documents']][20:], [f'b{i}' for i in range(20, 30)])

    def test_backend_skip_is_explicit_and_silent_when_off(self):
        with patch.dict(os.environ, {'RAG_WIKI_MODE': 'off'}):
            with self.assertNoLogs('smart_cs.retrieval.wiki', level='WARNING'):
                record_backend_skip('llamaindex')
        with patch.dict(os.environ, {'RAG_WIKI_MODE': 'augment'}):
            with self.assertLogs('smart_cs.retrieval.wiki', level='WARNING') as logs:
                record_backend_skip('llamaindex')
            self.assertIn('reason=unsupported_backend', logs.output[0])

    def test_metric_event_is_recorded_and_summarized(self):
        from smart_cs.observability.context import RunObservation, run_context
        from smart_cs.performance.runtime import summary
        observation = RunObservation('run', 'req', 'trace')
        token = run_context.set(observation)
        try:
            emit_wiki_metric({'mode': 'augment', 'outcome': 'augmented', 'matched_topics': 1,
                              'valid_topics': 1, 'extra_count': 2, 'budget': 4, 'K': 20,
                              'base_count': 20, 'embedding_calls': 0, 'duration_ms': 12.5,
                              'topic_ids': ['t1'], 'extra_chunk_ids': ['c1', 'c2'],
                              'replaced_chunk_ids': ['b18', 'b19'], 'index_id': 'idx'})
        finally:
            run_context.reset(token)
        summary_value = summary(observation)
        self.assertEqual(summary_value['wiki_augment']['calls'], 1)
        self.assertEqual(summary_value['wiki_augment']['outcomes'], {'augmented': 1})
        self.assertEqual(summary_value['wiki_augment']['extra_chunks'], 2)


class WikiAugmentorTests(WikiFixture, unittest.IsolatedAsyncioTestCase):
    async def publish_topic(self, docs: list[tuple[str, str]], *, key='refund.after_return',
                            families: list[str] | None = None, terms: list[str] | None = None,
                            aliases: list[str] | None = None):
        families = families or [f'family-{index}' for index in range(len(docs))]
        doc_ids = []
        for index, (body, family) in enumerate(zip([item[0] for item in docs], families)):
            doc_ids.append(await self.add_document(body, family=family, title=f'资料{index}', version='v1'))
        index = await self.build_index()
        topic = await self.create_topic(key, families=families, terms=terms or ['退货签收'])
        chunks = [ (await self.chunks(doc_id))[0] for doc_id in doc_ids ]
        claims_payload = []
        merged_payload = []
        for position, chunk in enumerate(chunks):
            claim_key = f'claim_{position}'
            claims_payload.append(claim(claim_key, f'断言{position}引用原文。', chunk.id, chunk.content))
            merged_payload.append(merged_claim(claim_key, f'断言{position}引用原文。', [f'e-{position + 1}']))
        model = ScriptedModel(extract(*claims_payload),
                              merge('退货签收主题', aliases or ['寄回了还没退款'], merged_payload))
        compiled = await WikiCompiler(self.db, model=model, clock=self.clock).compile(topic['id'])
        self.assertEqual(compiled['status'], 'in_review')
        published = await self.admin_service.publish(self.admin, compiled['revision_id'], WikiPublishRequest(
            expected_active_revision_id=None, expected_index_id=index['index_id'],
            client_request_id='pub-' + key, review_note='fixture'))
        self.assertEqual(published['status'], 'published')
        return {'topic': topic, 'revision_id': compiled['revision_id'], 'index': index,
                'doc_ids': doc_ids, 'chunks': chunks}

    def fake_fetcher(self, scores: dict[str, float] | None = None):
        scores = scores or {}
        calls = []

        async def fetch(_augmentor, session, context, index_obj, chunk_ids):
            calls.append({'index_id': index_obj.id, 'chunk_ids': list(chunk_ids), 'vector': context.get('vector')})
            result = {}
            for chunk_id in chunk_ids:
                chunk = await session.get(KnowledgeChunk, chunk_id)
                if chunk is None:
                    continue
                document = await session.get(KnowledgeDocument, chunk.document_id)
                distance = 1.0 - scores.get(chunk_id, 0.8)
                result[chunk_id] = DenseRetriever(self.db, self.adapter, clock=self.clock).serialize(
                    chunk, document, index_obj, distance)
            return result
        return fetch, calls

    async def test_augment_uses_revalidated_evidence_real_scores_and_merges_before_rerank(self):
        setup = await self.publish_topic([('签收商品后应在七日内申请退货退款。', 'family-a'),
                                          ('退回商品完好的应在收到退回商品之日起七日内返还价款。', 'family-b')],
                                         terms=['退货签收'], aliases=['寄回了还没退款'])
        base = [simple_doc(f'b{i}') for i in range(10)]
        chunk_ids = [chunk.id for chunk in setup['chunks']]
        fetch, calls = self.fake_fetcher({chunk_ids[0]: 0.71, chunk_ids[1]: 0.93})
        dense = DenseRetriever(self.db, self.adapter, clock=self.clock)
        config = WikiConfig(mode='augment', max_topics=2, max_extra_chunks=4, timeout_ms=5000)
        augmentor = WikiAugmentor(self.db, dense, config=config, clock=self.clock)
        context = {'vector': [1.0] + [0.0] * 1023, 'index_id': setup['index']['index_id'],
                   'expected': setup['index']['embedding_identity']}
        with patch.object(WikiAugmentor, '_restricted_documents', fetch):
            outcome = await augmentor.augment('寄回了还没退款，钱什么时候到？', base, 10, context=context,
                                              candidate_k=20)
        self.assertEqual(outcome['mode'], 'augment')
        self.assertEqual(outcome['outcome'], 'augmented')
        merged_ids = [doc['id'] for doc in outcome['documents']]
        self.assertEqual(merged_ids[:8], [f'b{i}' for i in range(8)])
        self.assertEqual(set(merged_ids[8:10]), set(chunk_ids))
        self.assertEqual(len(outcome['documents']), 10)
        # Real cosine-derived scores from dense.serialize (1 - distance), not topic relevance.
        scores = {doc['id']: doc['score'] for doc in outcome['documents'] if doc['id'] in chunk_ids}
        self.assertAlmostEqual(scores[chunk_ids[0]], 0.71)
        self.assertAlmostEqual(scores[chunk_ids[1]], 0.93)
        self.assertEqual(outcome['metrics']['embedding_calls'], 0)
        self.assertEqual(outcome['metrics']['valid_topics'], 1)
        self.assertEqual(calls[0]['index_id'], setup['index']['index_id'])
        # Extra candidates are original chunk documents with normal citation metadata.
        for doc in outcome['documents'][8:10]:
            self.assertIn(doc['id'], chunk_ids)
            self.assertNotIn('wiki_revision_id', doc)
            self.assertIn('document_id', doc['metadata'])
            self.assertEqual(doc['metadata']['index_id'], setup['index']['index_id'])
        # Final citation anchors only use original chunk ids, never a wiki revision id.
        from smart_cs.retrieval.grounding import GroundedAnswerService
        draft = SimpleNamespace(claims=[SimpleNamespace(
            text='签收后七日内申请退货退款。',
            references=[SimpleNamespace(chunk_id=chunk_ids[0], quote=setup['chunks'][0].content)])])
        citations, _claims = GroundedAnswerService.anchors(draft, outcome['documents'])
        self.assertEqual(citations[0]['chunk_id'], chunk_ids[0])
        self.assertEqual(citations[0]['document_id'], setup['doc_ids'][0])
        self.assertEqual(citations[0]['quotes'][0]['text'], setup['chunks'][0].content)

    async def test_shadow_returns_identical_base_and_records_comparison(self):
        setup = await self.publish_topic([('签收商品后应在七日内申请退货退款。', 'family-a')],
                                         terms=['退货签收'], aliases=['寄回了还没退款'])
        base = [simple_doc(f'b{i}') for i in range(10)]
        chunk_id = setup['chunks'][0].id
        fetch, _ = self.fake_fetcher({chunk_id: 0.9})
        dense = DenseRetriever(self.db, self.adapter, clock=self.clock)
        augmentor = WikiAugmentor(self.db, dense, config=WikiConfig(mode='shadow', timeout_ms=5000), clock=self.clock)
        context = {'vector': [1.0] + [0.0] * 1023, 'index_id': setup['index']['index_id']}
        with patch.object(WikiAugmentor, '_restricted_documents', fetch):
            outcome = await augmentor.augment('寄回了还没退款', base, 10, context=context, candidate_k=20)
        self.assertEqual(outcome['documents'], base)
        self.assertEqual([doc['id'] for doc in outcome['merged_documents']][-1], chunk_id)
        self.assertEqual(outcome['metrics']['outcome'], 'shadow_compared')
        self.assertEqual(outcome['metrics']['extra_chunk_ids'], [chunk_id])

    async def test_no_match_and_broad_words_do_not_augment(self):
        setup = await self.publish_topic([('签收商品后应在七日内申请退货退款。', 'family-a')],
                                         terms=['退货签收'], aliases=['寄回了还没退款'])
        base = [simple_doc(f'b{i}') for i in range(10)]
        dense = DenseRetriever(self.db, self.adapter, clock=self.clock)
        augmentor = WikiAugmentor(self.db, dense, config=WikiConfig(mode='augment', timeout_ms=5000), clock=self.clock)
        context = {'vector': [1.0] + [0.0] * 1023, 'index_id': setup['index']['index_id']}
        for query in ['我要退款', '完全无关的问题']:
            outcome = await augmentor.augment(query, base, 10, context=context, candidate_k=20)
            self.assertEqual(outcome['documents'], base)
            self.assertEqual(outcome['outcome'], 'no_match')

    async def test_k_below_five_does_not_call_topic_sql_or_replace(self):
        setup = await self.publish_topic([('签收商品后应在七日内申请退货退款。', 'family-a')],
                                         terms=['退货签收'], aliases=['寄回了还没退款'])
        base = [simple_doc(f'b{i}') for i in range(3)]
        dense = DenseRetriever(self.db, self.adapter, clock=self.clock)
        augmentor = WikiAugmentor(self.db, dense, config=WikiConfig(mode='augment', timeout_ms=5000), clock=self.clock)
        outcome = await augmentor.augment('寄回了还没退款', base, 3, candidate_k=20)
        self.assertEqual(outcome['outcome'], 'no_budget')
        self.assertEqual(outcome['documents'], base)

    async def test_worker_down_read_side_revalidates_source_withdrawal(self):
        setup = await self.publish_topic([('签收商品后应在七日内申请退货退款。', 'family-a')],
                                         terms=['退货签收'], aliases=['寄回了还没退款'])
        base = [simple_doc(f'b{i}') for i in range(10)]
        chunk_id = setup['chunks'][0].id
        # Withdraw the source directly in SQL; no worker/stale-marking runs.
        await self.set_document_status(setup['doc_ids'][0], 'withdrawn')
        fetch, calls = self.fake_fetcher({chunk_id: 0.9})
        dense = DenseRetriever(self.db, self.adapter, clock=self.clock)
        augmentor = WikiAugmentor(self.db, dense, config=WikiConfig(mode='augment', timeout_ms=5000), clock=self.clock)
        context = {'vector': [1.0] + [0.0] * 1023, 'index_id': setup['index']['index_id']}
        with patch.object(WikiAugmentor, '_restricted_documents', fetch):
            outcome = await augmentor.augment('寄回了还没退款', base, 10, context=context, candidate_k=20)
        self.assertEqual(outcome['documents'], base)
        self.assertEqual(outcome['outcome'], 'stale')
        self.assertEqual(calls, [])
        async with self.db.sessions() as session:
            revision = await session.get(WikiRevision, setup['revision_id'])
            self.assertEqual(revision.status, 'published')  # read side did not depend on stale marking

    async def test_permission_tightening_removes_evidence_and_fails_open_to_base(self):
        setup = await self.publish_topic([('签收商品后应在七日内申请退货退款。', 'family-a')],
                                         terms=['退货签收'], aliases=['寄回了还没退款'])
        base = [simple_doc(f'b{i}') for i in range(10)]
        chunk_id = setup['chunks'][0].id
        async with self.db.sessions.begin() as session:
            document = await session.get(KnowledgeDocument, setup['doc_ids'][0])
            document.access_scope = 'support'
        fetch, _ = self.fake_fetcher({chunk_id: 0.9})
        dense = DenseRetriever(self.db, self.adapter, clock=self.clock)
        augmentor = WikiAugmentor(self.db, dense, config=WikiConfig(mode='augment', timeout_ms=5000), clock=self.clock)
        context = {'vector': [1.0] + [0.0] * 1023, 'index_id': setup['index']['index_id']}
        with patch.object(WikiAugmentor, '_restricted_documents', fetch):
            outcome = await augmentor.augment('寄回了还没退款', base, 10, context=context, candidate_k=20)
        self.assertEqual(outcome['documents'], base)
        self.assertEqual(outcome['outcome'], 'stale')

    async def test_timeout_and_invalid_evidence_fallback_to_verified_base_only(self):
        base = [simple_doc(f'b{i}') for i in range(10)]
        dense = SimpleNamespace(active=None, adapter=None)
        augmentor = WikiAugmentor(self.db, dense, config=WikiConfig(mode='augment', timeout_ms=10), clock=self.clock)

        async def slow(*args, **kwargs):
            import asyncio
            await asyncio.sleep(0.2)
            raise AssertionError('must time out')

        with patch.object(augmentor, '_augment_core', slow):
            outcome = await augmentor.augment('寄回了还没退款', base, 10, candidate_k=20)
        self.assertEqual(outcome['outcome'], 'timeout')
        self.assertEqual(outcome['documents'], base)

        async def invalid(*args, **kwargs):
            raise WikiFallback('invalid_draft')

        with patch.object(augmentor, '_augment_core', invalid):
            outcome = await augmentor.augment('寄回了还没退款', base, 10, candidate_k=20)
        self.assertEqual(outcome['outcome'], 'fallback')
        self.assertEqual(outcome['documents'], base)

    async def test_index_switch_signal_and_pg_only_real_score_probe(self):
        if self.db.engine.dialect.name != 'postgresql':
            self.skipTest('Real pgvector cosine scoring requires the isolated PostgreSQL harness')
        setup = await self.publish_topic([('签收商品后应在七日内申请退货退款。', 'family-a')],
                                         terms=['退货签收'], aliases=['寄回了还没退款'])
        dense = DenseRetriever(self.db, self.adapter, clock=self.clock)
        augmentor = WikiAugmentor(self.db, dense, config=WikiConfig(mode='augment', timeout_ms=5000), clock=self.clock)
        base = [simple_doc('b0')]
        async with self.db.sessions() as session:
            index = await dense.active(session)
            chunk_id = setup['chunks'][0].id
            documents = await augmentor._restricted_documents(
                session, {'vector': [1.0] + [0.0] * 1023}, index, [chunk_id])
        self.assertIn(chunk_id, documents)
        self.assertAlmostEqual(documents[chunk_id]['score'], 0.6, places=3)


class FakeRetriever:
    def __init__(self, documents):
        self.documents = list(documents)
        self.calls = []

    async def search(self, query, top_k, **kwargs):
        self.calls.append({'query': query, 'top_k': top_k, **kwargs})
        return {'documents': list(self.documents)[:top_k]}


class BGEKnowledgeMemoryWikiTests(WikiFixture, unittest.IsolatedAsyncioTestCase):
    async def fake_cache(self, calls, *, fail=False):
        async def get_or_load(self, stage, query, configuration, loader, *, candidates=None):
            calls.append((stage, query))
            if fail:
                raise AssertionError('Enhanced rerank cache must be bypassed')
            return await loader()
        return get_or_load

    async def test_off_mode_makes_no_extra_calls_and_returns_identical_results(self):
        base = [simple_doc('a', '原文A', 0.9), simple_doc('b', '原文B', 0.7)]
        retriever = FakeRetriever(base)
        cache_calls = []
        with patch.dict(os.environ, {'RAG_WIKI_MODE': 'off'}, clear=False), \
                patch('smart_cs.retrieval.hybrid.configured_retriever', return_value=retriever), \
                patch('smart_cs.performance.cache.EvidenceCache.get_or_load', new=await self.fake_cache(cache_calls)), \
                patch('smart_cs.retrieval.wiki.WikiAugmentor', side_effect=AssertionError('off must not build augmentor')):
            memory = BGEKnowledgeMemory(self.db, clock=self.clock)
            statements = []
            def before(conn, cursor, statement, parameters, context, executemany):
                statements.append(statement)
            event.listen(self.db.engine.sync_engine, 'before_cursor_execute', before)
            try:
                result = await memory.search('退款问题', 20)
            finally:
                event.remove(self.db.engine.sync_engine, 'before_cursor_execute', before)
        self.assertEqual(result, base)
        self.assertEqual(retriever.calls, [{'query': '退款问题', 'top_k': 20}])
        self.assertEqual(cache_calls, [('search', '退款问题')])
        self.assertEqual(statements, [])

    async def test_shadow_and_augment_wiring_return_base_or_merged(self):
        base = [simple_doc('a', '原文A', 0.9), simple_doc('b', '原文B', 0.7)]
        merged = [simple_doc('a', '原文A', 0.9), simple_doc('w', 'Wiki原文', 0.8)]
        augmentation_calls = []
        class FakeAugmentor:
            def __init__(self, *args, **kwargs):
                pass
            async def augment(self, query, base_documents, top_k, *, context=None, candidate_k=20):
                augmentation_calls.append({'query': query, 'top_k': top_k, 'context': dict(context or {})})
                return {'documents': merged if self_mode['mode'] == 'augment' else base_documents,
                        'outcome': 'augmented', 'metrics': {'outcome': 'augmented'}}
        for mode, expected in [('shadow', base), ('augment', merged)]:
            self_mode = {'mode': mode}
            retriever = FakeRetriever(base)
            with self.subTest(mode=mode), patch.dict(os.environ, {'RAG_WIKI_MODE': mode}, clear=False), \
                    patch('smart_cs.retrieval.hybrid.configured_retriever', return_value=retriever), \
                    patch('smart_cs.performance.cache.EvidenceCache.get_or_load',
                          new=await self.fake_cache([])), \
                    patch('smart_cs.retrieval.wiki.WikiAugmentor', FakeAugmentor):
                memory = BGEKnowledgeMemory(self.db, clock=self.clock)
                result = await memory.search('退款问题', 20)
            self.assertEqual(result, expected)
            self.assertEqual(len(augmentation_calls), 1 if mode == 'shadow' else 2)

    async def test_index_switch_retries_base_rerun_once_then_fails_closed(self):
        base = [simple_doc('a', '原文A', 0.9)]
        retriever = FakeRetriever(base)
        attempts = []
        class SwitchingAugmentor:
            def __init__(self, *args, **kwargs):
                pass
            async def augment(self, query, base_documents, top_k, *, context=None, candidate_k=20):
                attempts.append(1)
                if len(attempts) == 1:
                    raise WikiIndexChanged()
                return {'documents': [simple_doc('w')], 'outcome': 'augmented', 'metrics': {}}
        with patch.dict(os.environ, {'RAG_WIKI_MODE': 'augment'}, clear=False), \
                patch('smart_cs.retrieval.hybrid.configured_retriever', return_value=retriever), \
                patch('smart_cs.performance.cache.EvidenceCache.get_or_load', new=await self.fake_cache([])), \
                patch('smart_cs.retrieval.wiki.WikiAugmentor', SwitchingAugmentor):
            memory = BGEKnowledgeMemory(self.db, clock=self.clock)
            result = await memory.search('退款问题', 20)
        self.assertEqual(result, [simple_doc('w')])
        self.assertEqual(len(retriever.calls), 2)
        self.assertEqual(len(attempts), 2)

        class AlwaysSwitching:
            def __init__(self, *args, **kwargs):
                pass
            async def augment(self, *args, **kwargs):
                raise WikiIndexChanged()
        with patch.dict(os.environ, {'RAG_WIKI_MODE': 'augment'}, clear=False), \
                patch('smart_cs.retrieval.hybrid.configured_retriever', return_value=FakeRetriever(base)), \
                patch('smart_cs.performance.cache.EvidenceCache.get_or_load', new=await self.fake_cache([])), \
                patch('smart_cs.retrieval.wiki.WikiAugmentor', AlwaysSwitching):
            memory = BGEKnowledgeMemory(self.db, clock=self.clock)
            with self.assertRaisesRegex(ApplicationError, 'INDEX_ACTIVE_CHANGED'):
                await memory.search('退款问题', 20)

    async def test_augment_rerank_bypasses_enhanced_rerank_cache(self):
        base = [simple_doc('a', '原文A', 0.9)]
        with patch.dict(os.environ, {'RAG_WIKI_MODE': 'augment'}, clear=False):
            memory = BGEKnowledgeMemory(self.db, clock=self.clock)
        cache_calls = []
        async def rank(self_reranker, query, documents, *, revalidate):
            return {'documents': [dict(documents[0], rerank_score=0.9)]}
        with patch('smart_cs.memory.bge_memory.CrossEncoderReranker.rank', new=rank), \
                patch('smart_cs.performance.cache.EvidenceCache.get_or_load',
                      new=await self.fake_cache(cache_calls, fail=True)):
            result = await memory.rerank('退款问题', base, top_k=3)
        self.assertEqual(result[0]['rerank_score'], 0.9)
        self.assertEqual(cache_calls, [])
