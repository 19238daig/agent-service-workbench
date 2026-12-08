"""Optional LlamaIndex retrieval backend.

LlamaIndex owns the index and vector retrieval. The existing permission/version
filter and citation/support validation stay in this project: LlamaIndex nodes
carry a ``kb_document_id`` used for pre-retrieval metadata filtering, and the
mapped documents keep the original citation metadata.
"""
from __future__ import annotations

import json
from typing import Any

from pydantic import PrivateAttr
from llama_index.core import StorageContext, VectorStoreIndex
from llama_index.core.embeddings import BaseEmbedding
from llama_index.core.schema import TextNode
from llama_index.core.vector_stores import FilterOperator, MetadataFilter, MetadataFilters, SimpleVectorStore
from sqlalchemy import select

from smart_cs.db.database import configured_database
from smart_cs.db.models import KnowledgeChunk, KnowledgeDocument, KnowledgeEmbedding
from smart_cs.retrieval.clients import LocalModels
from smart_cs.retrieval.dense import DenseRetriever
from smart_cs.retrieval.evidence import metadata
from smart_cs.retrieval.policy import business_date, current_document_ids
from smart_cs.retrieval.reranking import CrossEncoderReranker
from smart_cs.schemas.errors import ApplicationError
from smart_cs.services.access import principal_context


class LocalBGEQueryEmbedding(BaseEmbedding):
    """Wrap the existing local BGE-M3 HTTP service for LlamaIndex queries."""

    _models: Any = PrivateAttr()

    def __init__(self, models=None, **kwargs):
        super().__init__(**kwargs)
        self._models = models

    @property
    def models(self):
        if self._models is None:
            self._models = LocalModels()
        return self._models

    def _get_query_embedding(self, query: str) -> list[float]:
        return self.models.embed([query])[0]

    async def _aget_query_embedding(self, query: str) -> list[float]:
        return (await self.models.aembed([query]))[0]

    def _get_text_embedding(self, text: str) -> list[float]:
        return self.models.embed([text])[0]

    def _get_text_embeddings(self, texts: list[str]) -> list[list[float]]:
        return self.models.embed(texts)


def _to_node(document: dict[str, Any], embedding: list[float]) -> TextNode:
    meta = dict(document.get("metadata") or {})
    meta["kb_document_id"] = meta.pop("document_id")
    meta["source"] = document.get("source", "")
    meta["chunk_sha256"] = document.get("chunk_sha256") or ""
    meta["block_url"] = document.get("block_url") or ""
    locator = meta.pop("locator", None)
    meta["locator_json"] = json.dumps(locator, ensure_ascii=False) if locator is not None else ""
    return TextNode(text=document["content"], id_=document["id"], metadata=meta, embedding=embedding)


def _from_node(node, score: float | None) -> dict[str, Any]:
    meta = dict(node.metadata)
    meta["document_id"] = meta.pop("kb_document_id")
    locator_json = meta.pop("locator_json", "")
    meta["locator"] = json.loads(locator_json) if locator_json else None
    source = meta.pop("source", "")
    meta.pop("chunk_sha256", None)
    meta.pop("block_url", None)
    return {"id": node.id_, "content": node.text or "", "source": source,
            "score": float(score) if score is not None else 0.0, "metadata": meta}


class LlamaIndexMemory:
    local_rag = True
    grounded = True
    retrieval_mode = "llamaindex_inmemory"
    candidate_k = 20
    context_k = 3

    def __init__(self, database=None, *, clock=business_date, reranker=None, embedding=None):
        self.database = database
        self.clock = clock
        self.reranker = reranker or CrossEncoderReranker()
        self._index: VectorStoreIndex | None = None
        self._node_count = 0
        self._embedding = embedding or LocalBGEQueryEmbedding()

    @classmethod
    async def create(cls, database, *, clock=business_date) -> "LlamaIndexMemory":
        memory = cls(database, clock=clock)
        await memory._load_database()
        return memory

    @classmethod
    async def from_documents(cls, documents: list[dict[str, Any]], *, clock=business_date) -> "LlamaIndexMemory":
        memory = cls(None, clock=clock)
        if not documents:
            memory._build([])
            return memory
        vectors = await LocalModels().aembed([doc["content"] for doc in documents])
        memory._build([_to_node(doc, vector) for doc, vector in zip(documents, vectors)])
        return memory

    async def _load_database(self) -> None:
        if self.database is None:
            raise ApplicationError("DATABASE_URL is required", "LlamaIndex backend needs PostgreSQL.", 503)
        async with self.database.sessions() as session:
            index = await DenseRetriever(self.database).active(session)
            rows = (await session.execute(
                select(KnowledgeChunk, KnowledgeDocument, KnowledgeEmbedding).join(
                    KnowledgeDocument, KnowledgeDocument.id == KnowledgeChunk.document_id).join(
                    KnowledgeEmbedding, KnowledgeEmbedding.chunk_id == KnowledgeChunk.id).where(
                    KnowledgeEmbedding.index_id == index.id)
            )).all()
        nodes = []
        for chunk, document, embedding in rows:
            vector = json.loads(embedding.embedding) if isinstance(embedding.embedding, str) else list(embedding.embedding)
            base = metadata(chunk, document, index.id)
            base["chunk_sha256"] = chunk.content_hash
            base["block_url"] = f"/api/knowledge/documents/{document.id}/chunks/{chunk.id}"
            nodes.append(_to_node({"id": chunk.id, "content": chunk.content, "source": document.source,
                                   "chunk_sha256": chunk.content_hash, "block_url": base["block_url"],
                                   "metadata": base}, vector))
        self._build(nodes)

    def _build(self, nodes: list[TextNode]) -> None:
        self._node_count = len(nodes)
        vector_store = SimpleVectorStore()
        context = StorageContext.from_defaults(vector_store=vector_store)
        self._index = VectorStoreIndex(nodes, storage_context=context, embed_model=self._embedding)

    async def _allowed_ids(self, identity) -> list[str]:
        if self.database is None:
            return []
        day = self.clock()
        async with self.database.sessions() as session:
            rows = (await session.execute(
                select(KnowledgeDocument.id).where(KnowledgeDocument.id.in_(current_document_ids(identity, day)))
            )).scalars().all()
        return list(rows)

    async def search(self, query: str, top_k: int = 20, *, identity=None) -> list[dict[str, Any]]:
        if self._index is None:
            raise ApplicationError("LLAMAINDEX_INDEX_MISSING", "LlamaIndex index is not loaded.", 503)
        if self._node_count == 0:
            return []
        identity = identity or principal_context.get()
        allowed = await self._allowed_ids(identity)
        if self.database is not None and not allowed:
            return []
        filters = None
        if self.database is not None:
            filters = MetadataFilters(filters=[
                MetadataFilter(key="kb_document_id", value=allowed, operator=FilterOperator.IN)
            ])
        retriever = self._index.as_retriever(similarity_top_k=top_k, filters=filters)
        nodes = await retriever.aretrieve(query)
        return [_from_node(item.node, item.score) for item in nodes]

    async def revalidate(self, documents: list[dict[str, Any]]) -> None:
        if self.database is None or not documents:
            return
        allowed = set(await self._allowed_ids(principal_context.get()))
        for document in documents:
            if document.get("metadata", {}).get("document_id") not in allowed:
                raise ApplicationError("RETRIEVAL_AUTHORIZATION_CHANGED", "资料授权或版本已变化。", 409)

    async def rerank(self, query: str, documents: list[dict[str, Any]], top_k: int = 3) -> list[dict[str, Any]]:
        if not documents:
            return []
        result = await self.reranker.rank(query, documents, revalidate=self.revalidate)
        return result["documents"][:top_k]