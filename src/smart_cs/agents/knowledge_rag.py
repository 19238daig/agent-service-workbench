"""
知识检索Agent — RAG知识库问答
负责从向量数据库中检索相关文档，结合上下文生成准确回答。
实现完整的RAG流程：Query改写 → 向量检索 → 重排序 → 上下文注入 → 生成回答。
"""

from __future__ import annotations

from smart_cs.prompts import get_prompt_text

import json
import inspect
from typing import Any

from langchain_core.messages import BaseMessage, HumanMessage, SystemMessage
from langchain_openai import ChatOpenAI

from smart_cs.agents.context import append_step, latest_user_turn, record_model
from smart_cs.memory.long_term import LongTermMemory
from smart_cs.tracing.otel_config import trace_agent_call
from smart_cs.observability.models import invoke_model
from smart_cs.semantic.catalog import enabled as semantic_enabled
from smart_cs.semantic.contracts import SemanticRequest
from smart_cs.semantic.service import SemanticService
from smart_cs.services.access import principal_context
from smart_cs.retrieval.grounding import GroundedAnswerService
from smart_cs.retrieval.evidence import unavailable_reason
from smart_cs.schemas.errors import ApplicationError


RAG_SYSTEM_PROMPT = get_prompt_text("knowledge_rag", "system")

QUERY_REWRITE_PROMPT = get_prompt_text("knowledge_rag", "query_rewrite")


class KnowledgeRAGAgent:
    """知识检索Agent - 实现完整RAG流程"""

    def __init__(self, llm: ChatOpenAI, long_term_memory: LongTermMemory | None = None):
        self.llm = llm
        self.long_term_memory = long_term_memory or LongTermMemory()

    @trace_agent_call("rag_query_rewrite")
    async def rewrite_query(self, original_query: str, history: list[BaseMessage] | None = None, intent_details: dict | None = None) -> str:
        """Query改写：将口语化问题转为检索友好的查询"""
        messages = [
            SystemMessage(content="结合历史与意图信息，只改写当前问题用于检索，不要回答。"),
            *(history or []),
            HumanMessage(content=get_prompt_text("knowledge_rag", "query_rewrite").format(query=original_query) + "\n意图信息：" + json.dumps(intent_details or {}, ensure_ascii=False)),
        ]
        response = await invoke_model(self.llm, messages)
        return response.content.strip()

    @trace_agent_call("rag_retrieve")
    async def retrieve_documents(self, query: str, top_k: int = 5) -> list[dict]:
        """从向量数据库检索相关文档"""
        docs = self.long_term_memory.search(query, top_k=top_k)
        return await docs if inspect.isawaitable(docs) else docs

    @trace_agent_call("rag_rerank")
    async def rerank_documents(
        self, query: str, documents: list[dict], top_k: int = 3
    ) -> list[dict]:
        """对检索结果重排序，提升相关性"""
        if not documents:
            return []
        if hasattr(self.long_term_memory, 'rerank'):
            return await self.long_term_memory.rerank(query, documents, top_k=top_k)

        doc_summaries = "\n".join(
            f"[{i}] {doc.get('content', '')[:200]}"
            for i, doc in enumerate(documents)
        )

        messages = [
            SystemMessage(content="你是一个文档相关性排序专家。"),
            HumanMessage(content=(
                f"用户查询: {query}\n\n"
                f"候选文档:\n{doc_summaries}\n\n"
                f"请返回最相关的{top_k}个文档的索引号，用逗号分隔，如: 0,2,4"
            )),
        ]

        response = await invoke_model(self.llm, messages)

        try:
            indices = [int(i.strip()) for i in response.content.split(",")]
            reranked = [documents[i] for i in dict.fromkeys(indices) if 0 <= i < len(documents)][:top_k]
        except (ValueError, IndexError):
            reranked = documents[:top_k]

        return reranked

    @trace_agent_call("rag_generate")
    async def generate_answer(self, query: str, context_docs: list[dict]) -> str:
        """基于检索文档生成回答"""
        if not context_docs:
            return "抱歉，知识库中暂未找到与您问题相关的信息。建议您联系人工客服获取帮助。"

        context = "\n\n---\n\n".join(
            f"[{i}] 来源: {doc.get('source', '未知')}；页码: {doc.get('metadata', {}).get('page') or 'HTML/文本'}；章节: {doc.get('metadata', {}).get('heading', '')}；版本: {doc.get('metadata', {}).get('version', '')}；适用范围: {doc.get('metadata', {}).get('collection', '')}\n内容: {doc.get('content', '')}"
            for i,doc in enumerate(context_docs,1)
        )

        messages = [
            SystemMessage(content=get_prompt_text("knowledge_rag", "system")),
            HumanMessage(content=(
                f"用户问题: {query}\n\n"
                f"检索到的参考文档:\n{context}"
            )),
        ]

        response = await invoke_model(self.llm, messages)
        return response.content

    async def candidates(self, state, original_query, history, *, verified):
        from smart_cs.performance.rewrite import needs_rewrite
        rewritten_query = await self.rewrite_query(original_query, history, state.get("intent_details", {})) if needs_rewrite(original_query,history,local=verified) else original_query

        candidate_k = getattr(self.long_term_memory, 'candidate_k', 20) if verified else 5
        context_k = getattr(self.long_term_memory, 'context_k', 3)
        actor = principal_context.get()
        semantic_metadata = {}
        if verified and semantic_enabled() and actor and actor.authenticated:
            semantics = SemanticService(search=self.retrieve_documents, rerank=self.rerank_documents)
            candidates = await semantics.invoke(SemanticRequest(operation='policy_lookup', arguments={
                'query': rewritten_query, 'candidate_k': candidate_k, 'context_k': context_k,
            }), actor)
            retrieved_count, reranked_docs = candidates.retrieved_count, candidates.documents
            semantic_metadata = {'semantic_version': candidates.semantic_version}
        else:
            raw_docs = await self.retrieve_documents(rewritten_query, top_k=candidate_k)
            retrieved_count = len(raw_docs)
            reranked_docs = await self.rerank_documents(rewritten_query, raw_docs, top_k=context_k)
        return retrieved_count, reranked_docs, semantic_metadata

    @trace_agent_call("knowledge_rag_process")
    async def process(self, state: dict[str, Any]) -> dict[str, Any]:
        if not state.get("messages"):
            return state
        original_query, history = latest_user_turn(state['messages'])
        bge = getattr(self.long_term_memory, 'local_rag', False)
        verified = bge or getattr(self.long_term_memory, 'grounded', False)
        identity = principal_context.get()
        strict = verified or state.get('review_protocol') == 'dual-review-v1' or (identity and identity.authenticated)
        retrieved_count, reranked_docs, semantic_metadata = 0, [], {}
        if strict:
            try:
                if not verified:
                    raise ApplicationError('UNVERIFIED_RETRIEVER', '缺少可复核的检索来源。', 503)
                retrieved_count, reranked_docs, semantic_metadata = await self.candidates(state, original_query, history, verified=True)
                style = state.get('memory_context', {}).get('reply_style')
                grounded = await GroundedAnswerService(self.llm, revalidate=self.long_term_memory.revalidate,
                                                       reply_style=style).answer(original_query, reranked_docs)
            except Exception as error:
                reason = unavailable_reason(error)
                if reason is None:
                    raise
                grounded = GroundedAnswerService.stopped(reason)
            answer, citations = grounded['answer'], grounded['citations']
        else:
            # This path is the explicitly labelled offline legacy demo only.
            retrieved_count, reranked_docs, semantic_metadata = await self.candidates(state, original_query, history, verified=False)
            answer = await self.generate_answer(original_query, reranked_docs)
            citations = []
            grounded = {'status': 'legacy_demo', 'reason_code': 'unverified_demo', 'claims': [], 'support_check': 'not_checked', 'protocol': 'legacy_demo'}

        model_bundle = getattr(self.long_term_memory, 'models', None)
        remote_embedding = getattr(model_bundle, 'embedding_provider', 'local') == 'remote'
        remote_rerank = getattr(model_bundle, 'rerank_provider', 'local') == 'remote'
        embedding_label = (f"{getattr(model_bundle, 'model', 'bge-m3')} (remote API)" if remote_embedding
                           else 'bge-m3 (local GGUF)') if bge else ''
        reranker_label = (f"{getattr(model_bundle, 'rerank_model', 'bge-reranker-v2-m3')} (remote API)" if remote_rerank
                          else 'bge-reranker-v2-m3') if bge else ''
        return {
            **state,
            "knowledge_evidence": {
                **semantic_metadata,
                "retrieved_count": retrieved_count, "used_count": len(citations) if strict else len(reranked_docs),
                "sources": list(dict.fromkeys(c['source'] for c in citations)) if strict else list(dict.fromkeys(doc.get("source", "未知") for doc in reranked_docs)),
                'citations':citations,
                **{key:grounded[key] for key in ['status','reason_code','claims','support_check','protocol']},
                'retrieval_mode':getattr(self.long_term_memory,'retrieval_mode','legacy_demo'),
                'embedding_model':embedding_label,
                'reranker_model':reranker_label,
                **({'rerank_configuration':self.long_term_memory.rerank_config.model_dump()}
                   if hasattr(self.long_term_memory,'rerank_config') else {}),
            },
            "current_agent": "knowledge_rag",
            "agent_steps": append_step(state, "knowledge_rag"),
            "agent_models": record_model(state, "knowledge_rag", self.llm),
            "sub_results": {
                **state.get("sub_results", {}),
                "knowledge_rag": answer,
            },
        }
