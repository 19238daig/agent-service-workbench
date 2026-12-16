"""Admin-only LLM Wiki HTTP contracts and wiki_compile job submission."""
from __future__ import annotations

import unittest
from uuid import uuid4

import httpx
from fastapi import FastAPI, Request

from smart_cs.api.dependencies import current_identity
from smart_cs.api.jobs import router as jobs_router
from smart_cs.api.observability import install_error_handlers
from smart_cs.api.wiki import router as wiki_router
from smart_cs.schemas.identity import IdentityContext
from smart_cs.services.wiki_compiler import WikiCompiler
from test_wiki_compiler import ScriptedModel, claim, extract, merge, merged_claim
from wiki_fixture import WikiFixture


class WikiApiTests(WikiFixture, unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.app = FastAPI()
        install_error_handlers(self.app)
        self.app.include_router(wiki_router)
        self.app.include_router(jobs_router)
        self.app.state.database = self.db

        async def identity(request: Request):
            if request.headers.get('x-test-user') == 'customer':
                return self.customer
            return self.admin

        self.app.dependency_overrides[current_identity] = identity

    async def request(self, method: str, url: str, *, json=None, user: str = 'admin'):
        headers = {'x-test-user': user} if user else {}
        transport = httpx.ASGITransport(app=self.app)
        async with httpx.AsyncClient(transport=transport, base_url='http://test') as client:
            return await client.request(method, url, json=json, headers=headers)

    async def prepare_revision(self):
        document_id = await self.add_document('签收商品后应在七日内申请退货退款。', family='returns-policy')
        index = await self.build_index()
        created = await self.request('POST', '/api/admin/wiki/topics', json={
            'domain': 'consumer_reference', 'topic_key': 'refund.after_return',
            'selector': {'source_families': ['returns-policy'], 'topic_terms': ['退货签收']}})
        self.assertEqual(created.status_code, 201, created.text)
        topic = created.json()
        chunk = (await self.chunks(document_id))[0]
        model = ScriptedModel(
            extract(claim('rule', '签收后七日内申请退货退款。', chunk.id, chunk.content)),
            merge('退货签收主题', ['寄回了还没退款'],
                  [merged_claim('rule', '签收后七日内申请退货退款。', ['e-1'])]),
        )
        compiled = await WikiCompiler(self.db, model=model, clock=self.clock).compile(topic['id'])
        return {'topic': topic, 'revision': compiled, 'index': index, 'chunk': chunk}

    async def test_admin_only_topic_list_detail_and_validation_errors(self):
        setup = await self.prepare_revision()
        denied = await self.request('GET', '/api/admin/wiki/topics', user='customer')
        self.assertEqual(denied.status_code, 403)
        self.assertEqual(denied.json()['error']['code'], 'FORBIDDEN')
        denied_post = await self.request('POST', '/api/admin/wiki/topics', user='customer', json={})
        self.assertEqual(denied_post.status_code, 403)
        listing = await self.request('GET', '/api/admin/wiki/topics')
        self.assertEqual(listing.status_code, 200)
        data = listing.json()
        self.assertEqual(data['total'], 1)
        self.assertEqual(data['topics'][0]['topic_key'], 'refund.after_return')
        detail = await self.request('GET', f"/api/admin/wiki/revisions/{setup['revision']['revision_id']}")
        self.assertEqual(detail.status_code, 200)
        body = detail.json()
        self.assertEqual(body['claims'][0]['evidence'][0]['quote'], setup['chunk'].content)
        self.assertTrue(body['can_publish'])
        invalid = await self.request('POST', '/api/admin/wiki/topics', json={
            'domain': 'consumer_reference', 'topic_key': 'refund.bad',
            'selector': {'source_families': ['returns-policy'], 'topic_terms': ['退款']}})
        self.assertEqual(invalid.status_code, 422)
        self.assertEqual(invalid.json()['error']['code'], 'VALIDATION_ERROR')

    async def test_publish_replay_conflict_withdraw_and_manual_revision_http(self):
        setup = await self.prepare_revision()
        revision_id = setup['revision']['revision_id']
        payload = {'expected_active_revision_id': None, 'expected_index_id': setup['index']['index_id'],
                   'client_request_id': 'http-pub-1', 'review_note': 'HTTP核对'}
        first = await self.request('POST', f'/api/admin/wiki/revisions/{revision_id}/publish', json=payload)
        self.assertEqual(first.status_code, 200, first.text)
        receipt = first.json()
        self.assertEqual(receipt['status'], 'published')
        replay = await self.request('POST', f'/api/admin/wiki/revisions/{revision_id}/publish', json=payload)
        self.assertEqual(replay.status_code, 200)
        self.assertEqual(replay.json(), receipt)
        conflict = await self.request('POST', f'/api/admin/wiki/revisions/{revision_id}/publish',
                                      json={**payload, 'review_note': '不同'})
        self.assertEqual(conflict.status_code, 409)
        self.assertEqual(conflict.json()['error']['code'], 'WIKI_IDEMPOTENCY_CONFLICT')
        manual_payload = {
            'base_revision_id': revision_id, 'client_request_id': 'manual-http-1',
            'title': '人工修订', 'aliases': ['人工别名'],
            'claims': [{'key': 'rule', 'statement': '人工修订断言。', 'conditions': [],
                        'exceptions': [], 'evidence': [{'chunk_id': setup['chunk'].id,
                                                       'quote': setup['chunk'].content}]}],
            'related_topics': [], 'open_questions': [], 'note': '人工',
        }
        manual = await self.request('POST', f"/api/admin/wiki/topics/{setup['topic']['id']}/revisions",
                                    json=manual_payload)
        self.assertEqual(manual.status_code, 201, manual.text)
        self.assertEqual(manual.json()['revision']['revision_no'], 2)
        replay_manual = await self.request('POST', f"/api/admin/wiki/topics/{setup['topic']['id']}/revisions",
                                           json=manual_payload)
        self.assertEqual(replay_manual.json()['revision']['id'], manual.json()['revision']['id'])
        withdraw_payload = {'expected_active_revision_id': revision_id, 'client_request_id': 'http-wd-1',
                            'reason': 'HTTP撤回', 'reason_code': 'manual_withdraw'}
        withdrawn = await self.request('POST', f"/api/admin/wiki/topics/{setup['topic']['id']}/withdraw",
                                       json=withdraw_payload)
        self.assertEqual(withdrawn.status_code, 200, withdrawn.text)
        self.assertEqual(withdrawn.json()['status'], 'withdrawn')
        replay_withdraw = await self.request('POST', f"/api/admin/wiki/topics/{setup['topic']['id']}/withdraw",
                                             json=withdraw_payload)
        self.assertEqual(replay_withdraw.json(), withdrawn.json())
        missing = await self.request('GET', '/api/admin/wiki/revisions/' + '0' * 32)
        self.assertEqual(missing.status_code, 404)
        self.assertEqual(missing.json()['error']['code'], 'WIKI_REVISION_NOT_FOUND')

    async def test_wiki_compile_job_submission_and_strict_contract(self):
        setup = await self.prepare_revision()
        submitted = await self.request('POST', '/api/admin/jobs', json={
            'idempotency_key': uuid4().hex,
            'work': {'kind': 'wiki_compile', 'topic_id': setup['topic']['id']}})
        self.assertEqual(submitted.status_code, 202, submitted.text)
        job = submitted.json()
        self.assertEqual(job['kind'], 'wiki_compile')
        self.assertEqual(job['binding']['topic_id'], setup['topic']['id'])
        self.assertEqual(job['binding']['index_id'], setup['index']['index_id'])
        for bad in [
            {'kind': 'wiki_compile', 'topic_id': setup['topic']['id'], 'activate': True},
            {'kind': 'wiki_compile', 'topic_id': 'wrong'},
            {'kind': 'wiki_compile', 'topic_id': setup['topic']['id'], 'actor_id': 'forged'},
        ]:
            rejected = await self.request('POST', '/api/admin/jobs', json={
                'idempotency_key': uuid4().hex, 'work': bad})
            self.assertEqual(rejected.status_code, 422)
            self.assertEqual(rejected.json()['error']['code'], 'VALIDATION_ERROR')
        denied = await self.request('POST', '/api/admin/jobs', user='customer', json={
            'idempotency_key': uuid4().hex,
            'work': {'kind': 'wiki_compile', 'topic_id': setup['topic']['id']}})
        self.assertEqual(denied.status_code, 403)
        unknown_topic = await self.request('POST', '/api/admin/jobs', json={
            'idempotency_key': uuid4().hex,
            'work': {'kind': 'wiki_compile', 'topic_id': 'a' * 32}})
        self.assertEqual(unknown_topic.status_code, 404)
        self.assertEqual(unknown_topic.json()['error']['code'], 'WIKI_TOPIC_NOT_FOUND')

    async def test_missing_database_returns_service_unavailable(self):
        self.app.state.database = None
        response = await self.request('GET', '/api/admin/wiki/topics')
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.json()['error']['code'], 'DATABASE_REQUIRED')
