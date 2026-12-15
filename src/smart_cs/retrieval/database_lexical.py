"""Bounded lexical search over currently visible, published ingestion snapshots."""
import asyncio
import os
from contextlib import nullcontext
from hashlib import sha256

from sqlalchemy import func, select
from sqlalchemy.orm import defer

from smart_cs.db.models import KnowledgeChunk, KnowledgeDocument, KnowledgeIngestion
from smart_cs.ingestion.pipeline import digest
from smart_cs.retrieval.evidence import LEXICAL_MODE, metadata, validate_citation
from smart_cs.retrieval.lexical import LexicalSnapshot
from smart_cs.retrieval.policy import COLLECTIONS, business_date, current_document_ids
from smart_cs.schemas.errors import ApplicationError

DEFAULT_MAX_CHUNKS = 512
MAX_CHUNKS_LIMIT = 4096


def configured_max_chunks():
    raw = os.getenv('RAG_LEXICAL_MAX_CHUNKS')
    if raw is None or raw.strip() == '':
        return DEFAULT_MAX_CHUNKS
    try:
        value = int(raw)
    except ValueError:
        raise ValueError('RAG_LEXICAL_MAX_CHUNKS must be an integer') from None
    if not 1 <= value <= MAX_CHUNKS_LIMIT:
        raise ValueError(f'RAG_LEXICAL_MAX_CHUNKS must be between 1 and {MAX_CHUNKS_LIMIT}')
    return value


class DatabaseLexicalMemory:
    retrieval_mode = LEXICAL_MODE
    grounded = True
    candidate_k = 20
    context_k = 3

    def __init__(self, database, *, clock=business_date, max_chunks=None):
        self.database = database
        self.clock = clock
        self.max_chunks = configured_max_chunks() if max_chunks is None else max_chunks

    def eligible(self, identity):
        document, chunk, receipt = KnowledgeDocument, KnowledgeChunk, KnowledgeIngestion
        # The ingestion receipt binds a concrete structured chunk set. Legacy
        # whole documents and orphaned chunks have no such publishable provenance.
        source_type = func.lower(document.source_type)
        return (select(chunk, document, receipt).select_from(chunk)
                .join(document, chunk.document_id == document.id)
                .join(receipt, receipt.document_id == document.id)
                .options(defer(document.content))
                .where(document.id.in_(current_document_ids(identity, self.clock())),
                       document.domain.in_(COLLECTIONS), document.file_path.is_not(None),
                       chunk.chunk_set == 'ingest-' + func.substr(receipt.profile_fingerprint, 1, 32),
                       *(~source_type.startswith(prefix) for prefix in ('synthetic', 'test', 'evaluation', 'dataset', 'demo'))))

    @staticmethod
    def document(chunk, document, receipt):
        locator = chunk.locator or {}
        if (document.content_hash != receipt.artifact_sha256 or len(document.content_hash) != 64
                or receipt.version != document.version or not document.file_path
                or receipt.acl_key != digest([document.access_scope, document.owner_id])
                or chunk.content_hash != sha256(chunk.content.encode()).hexdigest()
                or not locator.get('block_indices') or locator.get('version') != document.version
                or locator.get('artifact_sha256') != document.content_hash
                or locator.get('source_key') != receipt.source_key
                or (locator.get('page'), locator.get('heading'), locator.get('anchor')) !=
                   (chunk.source_page, chunk.heading, chunk.anchor)):
            raise ApplicationError('CITATION_BINDING_CHANGED', '资料内容或原件位置发生变化，请重新入库后查询。', 409)
        return {'id': chunk.id, 'content': chunk.content, 'source': document.source, 'title': document.title,
                'metadata': metadata(chunk, document, None)}

    async def search(self, query, top_k=20, *, identity=None):
        statement = self.eligible(identity).order_by(KnowledgeChunk.id).limit(self.max_chunks + 1)
        async with self.database.sessions() as session:
            rows = (await session.execute(statement)).all()
            if len(rows) > self.max_chunks:
                raise ApplicationError('LEXICAL_CAPACITY_EXCEEDED', '授权切片数超过轻量检索容量。', 503)
            documents = [self.document(*row) for row in rows]
        if not documents:
            return []
        def rank():
            return LexicalSnapshot(documents).search(query, top_k)
        return await asyncio.to_thread(rank)

    async def rerank(self, query, documents, top_k=3):
        return documents[:top_k]

    async def rows_by_id(self, ids, identity, *, session=None):
        statement = self.eligible(identity).where(KnowledgeChunk.id.in_(ids))
        async with (nullcontext(session) if session is not None else self.database.sessions()) as session:
            rows = (await session.execute(statement)).all()
            if len(rows) != len(set(ids)):
                raise ApplicationError('RETRIEVAL_AUTHORIZATION_CHANGED', '引用资料已不可用，请重新检索。', 409)
            return {chunk.id: (self.document(chunk, document, receipt), chunk, document)
                    for chunk, document, receipt in rows}

    async def revalidate(self, documents, identity=None):
        rows = await self.rows_by_id([doc['id'] for doc in documents], identity)
        for doc in documents:
            current = rows[doc['id']][0]
            if any(doc.get(key) != current[key] for key in ('source', 'content', 'metadata')):
                raise ApplicationError('CITATION_BINDING_CHANGED', '原件或切片已变化，请重新检索。', 409)

    async def revalidate_citations(self, citations, identity=None, *, session=None):
        rows = await self.rows_by_id([c['chunk_id'] for c in citations], identity, session=session)
        for citation in citations:
            _, chunk, document = rows[citation['chunk_id']]
            validate_citation(citation, chunk, document, None)
