"""Shared disposable SQLite fixture for LLM Wiki compiler/admin/retrieval tests."""
from __future__ import annotations

import asyncio
import os
import tempfile
from datetime import date
from pathlib import Path
from uuid import uuid4

from sqlalchemy import delete, select, update

from smart_cs.db.database import Database
from smart_cs.db.models import (
    AuthCredential, AuthSession, BackgroundJob, BackgroundJobEvent, KnowledgeAdminEvent,
    KnowledgeChunk, KnowledgeDocument, KnowledgeEmbedding, KnowledgeIngestion, RetrievalIndex,
    RetrievalIndexDocument, User, WikiClaim, WikiEvent, WikiEvidence, WikiLink, WikiRevision,
    WikiTerm, WikiTopic,
)
from smart_cs.ingestion.pipeline import IngestionPipeline
from smart_cs.retrieval.embedding import EmbeddingAdapter
from smart_cs.retrieval.indexes import DenseIndexBuilder
from smart_cs.schemas.identity import IdentityContext
from smart_cs.schemas.ingestion import DocumentSpec
from smart_cs.schemas.wiki import WikiTopicCreate
from smart_cs.services.wiki_admin import WikiAdminService
from test_dense_retrieval import StubModels


class WikiFixture:
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        cls.root = Path(cls.temp.name)
        cls.url = 'sqlite+aiosqlite:///' + (cls.root / 'wiki.db').as_posix()
        cls.schema = None
        if os.getenv('AUTH_VERIFY_SCHEMA'):
            cls.url = os.environ['DATABASE_URL']
            cls.schema = os.environ['AUTH_VERIFY_SCHEMA']

        async def initialize():
            db = Database(cls.url, schema=cls.schema)
            try:
                await db.initialize(create_schema=True)
                async with db.sessions.begin() as session:
                    for identifier, name, role in [('wiki-admin', 'Wiki Admin', 'admin'),
                                                   ('wiki-customer', 'Wiki Customer', 'customer')]:
                        user = await session.get(User, identifier)
                        if user is None:
                            session.add(User(id=identifier, display_name=name, role=role))
                        else:
                            user.role = role
                    await session.flush()
                    for identifier in ['wiki-admin', 'wiki-customer']:
                        credential = await session.get(AuthCredential, identifier)
                        if credential is None:
                            session.add(AuthCredential(user_id=identifier, login_name=identifier,
                                                       password_hash='fixture', enabled=True))
                        else:
                            credential.enabled = True
            finally:
                await db.close()

        asyncio.run(initialize())

    @classmethod
    def tearDownClass(cls):
        cls.temp.cleanup()

    async def asyncSetUp(self):
        self.db = Database(self.url, schema=self.schema)
        self.workspace = self.root / uuid4().hex
        self.workspace.mkdir(parents=True, exist_ok=True)
        self.day = date(2026, 11, 14)
        self.clock = lambda: self.day
        async with self.db.sessions.begin() as session:
            await session.execute(update(WikiTopic).values(active_revision_id=None))
            await session.execute(update(WikiRevision).values(base_revision_id=None))
            for model in [WikiEvent, WikiLink, WikiTerm, WikiEvidence, WikiClaim, WikiRevision,
                          WikiTopic, BackgroundJobEvent, BackgroundJob, KnowledgeAdminEvent,
                          KnowledgeEmbedding, RetrievalIndexDocument, RetrievalIndex,
                          KnowledgeChunk, KnowledgeIngestion, KnowledgeDocument, AuthSession]:
                await session.execute(delete(model))
            admin = await session.get(User, 'wiki-admin')
            admin.role = 'admin'
            credential = await session.get(AuthCredential, 'wiki-admin')
            credential.enabled = True
        self.admin = IdentityContext(subject_id='wiki-admin', role='admin', authenticated=True,
                                     mode='authenticated_session')
        self.customer = IdentityContext(subject_id='wiki-customer', role='customer', authenticated=True,
                                        mode='authenticated_session')
        self.models = StubModels()
        self.adapter = EmbeddingAdapter(self.models)
        self.admin_service = WikiAdminService(self.db, clock=self.clock)

    async def asyncTearDown(self):
        await self.db.close()

    async def add_document(self, body: str, *, family: str, title: str = '主题资料', version: str = 'v1',
                           domain: str = 'consumer_reference', scope: str = 'public', owner: str | None = None,
                           effective_from: str = '2020-01-01', effective_until: str | None = None,
                           source_type: str = 'business_document', status: str = 'published',
                           max_chars: int = 1000, overlap_chars: int = 0) -> str:
        path = self.workspace / f'{uuid4().hex}.md'
        path.write_text(body, encoding='utf-8')
        spec = DocumentSpec(source_key=family, title=title, version=version, domain=domain,
                            access_scope=scope, owner_id=owner, effective_from=effective_from,
                            effective_until=effective_until, source_type=source_type,
                            publisher='Test fixture', license='test-only')
        result = await IngestionPipeline(self.db, root=self.root).ingest(
            path, spec, {'chunker': 'structural', 'max_chars': max_chars, 'overlap_chars': overlap_chars})
        async with self.db.sessions.begin() as session:
            document = await session.get(KnowledgeDocument, result['document_id'])
            document.status = status
        return result['document_id']

    async def build_index(self, *, activate: bool = True) -> dict:
        return await DenseIndexBuilder(self.db, self.adapter, root=self.root).build(activate=activate)

    async def chunks(self, document_id: str):
        async with self.db.sessions() as session:
            return list((await session.scalars(select(KnowledgeChunk).where(
                KnowledgeChunk.document_id == document_id).order_by(KnowledgeChunk.ordinal))).all())

    async def create_topic(self, topic_key: str = 'refund.after_return', *,
                           families: list[str] | None = None,
                           terms: list[str] | None = None,
                           domain: str = 'consumer_reference') -> dict:
        payload = WikiTopicCreate.model_validate({
            'domain': domain, 'topic_key': topic_key,
            'selector': {'source_families': families or ['returns-policy'],
                         'topic_terms': terms or ['退货签收', '退款进度']},
        })
        return await self.admin_service.create_topic(self.admin, payload)

    async def count(self, model) -> int:
        from sqlalchemy import func
        async with self.db.sessions() as session:
            return await session.scalar(select(func.count()).select_from(model))

    async def set_document_status(self, document_id: str, status: str) -> None:
        async with self.db.sessions.begin() as session:
            await session.execute(update(KnowledgeDocument).where(
                KnowledgeDocument.id == document_id).values(status=status))
