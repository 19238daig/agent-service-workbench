"""Opt-in remote API adapters for embedding and reranking; defaults stay local."""
import asyncio
import json
import os
import unittest
from unittest.mock import AsyncMock, patch

import httpx

from smart_cs.retrieval.clients import LocalModels
from smart_cs.retrieval.embedding import EmbeddingAdapter
from smart_cs.retrieval.reranking import CrossEncoderReranker, RerankConfig, pipeline_identity
from smart_cs.schemas.errors import ApplicationError

ENV = {
    'RAG_EMBEDDING_PROVIDER': 'remote',
    'RAG_RERANK_PROVIDER': 'remote',
    'RAG_REMOTE_API_URL': 'http://127.0.0.1:9999/v1',
    'RAG_REMOTE_API_KEY': 'test-key',
    'RAG_EMBEDDING_MODEL': 'bge-m3',
    'RAG_RERANK_MODEL': 'bge-reranker-v2-m3',
    'RAG_REMOTE_TIMEOUT': '5',
}


def embedding_handler(calls, *, out_of_order=False, bad=False):
    def respond(request):
        calls.append(request)
        body = json.loads(request.content)
        assert request.url.path == '/v1/embeddings'
        assert body['model'] == 'bge-m3'
        if bad:
            return httpx.Response(200, json={'data': [{'index': i, 'embedding': [0.0] * 1024} for i in range(len(body['input']))]})
        rows = []
        for index in range(len(body['input'])):
            vector = [0.0] * 1024
            vector[index % 1024] = float(index + 1)
            rows.append({'index': index, 'embedding': vector})
        if out_of_order:
            rows.reverse()
        return httpx.Response(200, json={'data': rows})
    return respond


def rerank_handler(calls, *, results=None, status=200):
    def respond(request):
        calls.append(request)
        body = json.loads(request.content)
        assert request.url.path == '/v1/rerank'
        if status != 200:
            return httpx.Response(status, json={'error': 'unavailable'})
        payload = results if results is not None else [
            {'index': 1, 'relevance_score': 0.9}, {'index': 0, 'relevance_score': 0.2}]
        return httpx.Response(200, json={'results': payload})
    return respond


def document(identifier):
    return {'id': identifier, 'content': '测试条款 ' + identifier, 'source': 'fixture.txt',
            'score': 0.5, 'metadata': {'heading': '章节', 'index_id': 'fixture'}}


class RemoteEmbeddingTests(unittest.IsolatedAsyncioTestCase):
    async def test_embedding_provider_identity_and_ordered_vectors(self):
        calls = []
        with patch.dict(os.environ, {**ENV, 'RAG_EMBEDDING_API_BATCH': '2'}):
            models = LocalModels(transport=httpx.MockTransport(embedding_handler(calls, out_of_order=True)))
            self.assertEqual(models.embedding_identity(), {
                'embedding': 'remote-api:http://127.0.0.1:9999/v1|bge-m3', 'dimensions': 1024})
            identity = EmbeddingAdapter(models).identity()
            self.assertEqual(identity['provider'], 'remote-api')
            self.assertEqual(identity['dimensions'], 1024)
            vectors = await models.aembed(['一', '二'])
            self.assertEqual(len(vectors), 2)
            self.assertAlmostEqual(vectors[0][0], 1.0, places=5)
            self.assertAlmostEqual(vectors[1][1], 1.0, places=5)
            self.assertEqual(calls[-1].headers['authorization'], 'Bearer test-key')
            calls.clear()
            sync_vectors = await asyncio.to_thread(models.embed, ['一', '二', '三'])
            self.assertEqual(len(sync_vectors), 3)
            self.assertEqual(len(calls), 2)

    async def test_invalid_remote_embedding_payload_fails_closed(self):
        with patch.dict(os.environ, ENV):
            models = LocalModels(transport=httpx.MockTransport(embedding_handler([], bad=True)))
            with self.assertRaisesRegex(ApplicationError, 'EMBEDDING_RESPONSE_INVALID'):
                await models.aembed(['一'])


class RemoteRerankTests(unittest.IsolatedAsyncioTestCase):
    def config(self, **changes):
        return RerankConfig(expected_identity='a' * 64, **changes)

    def test_remote_provider_requires_https_and_key(self):
        with patch.dict(os.environ, {**ENV, 'RAG_REMOTE_API_URL': 'http://api.example.com/v1'}):
            with self.assertRaisesRegex(ApplicationError, 'RERANK_CONFIG_INVALID'):
                CrossEncoderReranker(self.config())
        with patch.dict(os.environ, {**ENV, 'RAG_REMOTE_API_KEY': ''}):
            with self.assertRaisesRegex(ApplicationError, 'RERANK_CONFIG_INVALID'):
                CrossEncoderReranker(self.config())

    async def test_remote_rerank_orders_scores_and_reports_provider(self):
        calls = []
        with patch.dict(os.environ, ENV):
            reranker = CrossEncoderReranker(self.config(), transport=httpx.MockTransport(rerank_handler(calls)))
            result = await reranker.rank('问题', [document('a'), document('b')], revalidate=AsyncMock())
            self.assertEqual([doc['id'] for doc in result['documents']], ['b', 'a'])
            self.assertEqual(result['audit']['provider'], 'remote-api')
            self.assertEqual(result['audit']['remote_model'], 'bge-reranker-v2-m3')
            self.assertEqual(result['audit']['normalization'], 'provider')
            self.assertFalse(result['audit']['scores_are_confidence'])
            body = json.loads(calls[0].content)
            self.assertEqual(body['model'], 'bge-reranker-v2-m3')
            self.assertEqual(body['query'], '问题')
            self.assertEqual(len(body['documents']), 2)
            self.assertEqual(body['top_n'], 2)
            self.assertEqual(calls[0].headers['authorization'], 'Bearer test-key')

    async def test_remote_logits_are_sigmoid_normalized_and_thresholded(self):
        calls = []
        payload = [{'index': 0, 'score': 2.0}, {'index': 1, 'score': -2.0}]
        with patch.dict(os.environ, ENV):
            reranker = CrossEncoderReranker(self.config(), transport=httpx.MockTransport(rerank_handler(calls, results=payload)))
            result = await reranker.rank('问题', [document('a'), document('b')], revalidate=AsyncMock())
            self.assertEqual(result['audit']['normalization'], 'sigmoid')
            self.assertEqual([doc['id'] for doc in result['documents']], ['a', 'b'])
            self.assertTrue(all(0 <= doc['rerank_score'] <= 1 for doc in result['ranked_candidates']))

    async def test_invalid_remote_rerank_payload_fails_closed(self):
        bad_payloads = [[], [{'index': 0, 'relevance_score': 0.5}],
                        [{'index': 0, 'relevance_score': 0.5}, {'index': 0, 'relevance_score': 0.4}],
                        [{'index': 0, 'relevance_score': True}, {'index': 1, 'relevance_score': 0.4}]]
        for payload in bad_payloads:
            with self.subTest(payload=payload), patch.dict(os.environ, ENV):
                reranker = CrossEncoderReranker(self.config(), transport=httpx.MockTransport(rerank_handler([], results=payload)))
                with self.assertRaisesRegex(ApplicationError, 'RERANK_RESPONSE_INVALID'):
                    await reranker.rank('问题', [document('a'), document('b')], revalidate=AsyncMock())

    async def test_remote_rerank_timeouts_and_errors_never_fall_back(self):
        def timeout(request):
            raise httpx.ReadTimeout('fixture')
        with patch.dict(os.environ, ENV):
            reranker = CrossEncoderReranker(self.config(), transport=httpx.MockTransport(timeout))
            with self.assertRaisesRegex(ApplicationError, 'RERANK_TIMEOUT'):
                await reranker.rank('问题', [document('a')], revalidate=AsyncMock())
            reranker = CrossEncoderReranker(self.config(), transport=httpx.MockTransport(rerank_handler([], status=503)))
            with self.assertRaisesRegex(ApplicationError, 'RERANK_UNAVAILABLE'):
                await reranker.rank('问题', [document('a')], revalidate=AsyncMock())

    def test_pipeline_identity_records_remote_provider(self):
        with patch.dict(os.environ, ENV):
            identity = pipeline_identity()
            self.assertEqual(identity['provider'], 'remote-api')
            self.assertEqual(identity['remote_model'], 'bge-reranker-v2-m3')
        with patch.dict(os.environ, {'RAG_RERANK_PROVIDER': 'local'}):
            self.assertNotIn('provider', pipeline_identity())


if __name__ == '__main__':
    unittest.main()
