"""LlamaIndex adapter: metadata mapping and in-memory retrieval contract."""
from __future__ import annotations

import unittest

from llama_index.core.embeddings import BaseEmbedding

from smart_cs.retrieval.llamaindex_backend import LlamaIndexMemory, _from_node, _to_node


class FakeEmbedding(BaseEmbedding):
    def _get_query_embedding(self, query: str) -> list[float]:
        return [1.0, 0.0]

    async def _aget_query_embedding(self, query: str) -> list[float]:
        return [1.0, 0.0]

    def _get_text_embedding(self, text: str) -> list[float]:
        return [1.0, 0.0]

    def _get_text_embeddings(self, texts: list[str]) -> list[list[float]]:
        return [[1.0, 0.0] for _ in texts]


def document():
    return {
        "id": "chunk-1", "content": "退款审核通过后一般在1至7个工作日内退回。", "source": "refund.md",
        "metadata": {"document_id": "doc-1", "version": "v1", "page": 2, "heading": "退款",
                     "url": "/file#page=2", "source_url": None, "collection": "consumer_reference",
                     "index_id": "dense-v1", "artifact_sha256": "a" * 64,
                     "locator": {"page": 2}, "effective_from": "2024-07-01", "effective_until": None},
    }


class AdapterTest(unittest.IsolatedAsyncioTestCase):
    def test_document_metadata_round_trip(self):
        node = _to_node(document(), [1.0, 0.0])
        self.assertEqual(node.metadata["kb_document_id"], "doc-1")
        mapped = _from_node(node, 0.9)
        self.assertEqual(mapped["metadata"]["document_id"], "doc-1")
        self.assertEqual(mapped["metadata"]["locator"], {"page": 2})
        self.assertEqual(mapped["source"], "refund.md")
        self.assertEqual(mapped["score"], 0.9)

    async def test_in_memory_search_returns_mapped_document(self):
        memory = LlamaIndexMemory(None, embedding=FakeEmbedding())
        memory._build([_to_node(document(), [1.0, 0.0])])
        rows = await memory.search("退款多久到账", 5)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["id"], "chunk-1")
        self.assertEqual(rows[0]["metadata"]["document_id"], "doc-1")

    async def test_empty_index_returns_empty_without_model_call(self):
        memory = await LlamaIndexMemory.from_documents([])
        self.assertEqual(await memory.search("任何问题", 5), [])


if __name__ == "__main__":
    unittest.main()