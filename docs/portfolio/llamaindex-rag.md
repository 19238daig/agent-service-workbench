# LlamaIndex 并行 RAG 后端

> 目标：在不替换现有可审计 RAG 链路的前提下，引入 LlamaIndex 做索引/检索，并用同一批评测对比。
> 默认后端仍是 `custom`；LlamaIndex 通过 `RAG_BACKEND=llamaindex` 显式启用。

## 1. 为什么不是全量替换

现有 RAG 有三项 LlamaIndex 默认不保证的能力：

- 权限/版本在 SQL 排序前过滤；
- 逐字引用锚定与引用元数据校验；
- 第二阶段支持性审查失败关闭。

因此 LlamaIndex 只接管 **索引和向量检索**，引用/支持审查仍由项目代码执行。

## 2. 实现

| 层 | 实现 |
|---|---|
| 框架 | `llama-index-core 0.12.52` |
| 存储 | `SimpleVectorStore`（内存），复用现有 616 个 chunk/向量 |
| Embedding | 自定义 `LocalBGEQueryEmbedding` 包装本地 BGE-M3 HTTP |
| 检索 | `VectorStoreIndex.as_retriever(similarity_top_k=...)` |
| 权限过滤 | `MetadataFilters` + `kb_document_id IN (...)` |
| 重排 | 复用现有 `bge-reranker-v2-m3` |
| 生成/引用 | 复用 `KnowledgeRAGAgent` + `GroundedAnswerService` |

**没有使用 `PGVectorStore`**：`llama-index-vector-stores-postgres 0.3.x` 要求 SQLAlchemy <2.1、asyncpg <0.30，会把主项目锁定的 SQLAlchemy 2.1.8 / asyncpg 0.32 降级。为了不动主环境，实验采用内存向量存储；616 个向量规模足够。

代码：

- [llamaindex_backend.py](src/smart_cs/retrieval/llamaindex_backend.py)
- [evaluate_llamaindex.py](scripts/evaluate_llamaindex.py)
- [requirements-llamaindex.txt](requirements-llamaindex.txt)

## 3. 结果（2026-12-08）

### 48 条检索查询

| 指标 | LlamaIndex | 精确 pgvector |
|---|---:|---:|
| Recall@5 | **100.00%** | baseline |
| Recall@10 | **100.00%** | baseline |
| p95 | **208.0 ms** | 1021.4 ms |

### 6 条 RAG E2E

- 成功率：**6/6（100%）**
- 未支持却放行：**0**

证据：[llamaindex-summary.json](llamaindex-summary.json)。

## 4. 口径与局限

- 索引是**内存存储**，不是 PostgreSQL 持久化；服务重启需要重建（启动时自动从现有表加载）。
- 只对比检索 top-10 与 6 条 fixture RAG case；不是生产准确率。
- 精确 pgvector 的 p95 包含当前 `DenseRetriever` 的 embedding + SQL 路径；LlamaIndex 的 p95 也包含 query embedding。两者实现不同，不能把 208ms vs 1021ms 直接解释为“LlamaIndex 快 5 倍”。
- 重排仍用同一个本地 reranker；没有使用 LlamaIndex 的 reranker。
- 默认 `RAG_BACKEND=custom`，LlamaIndex 不改主链路行为。

## 5. 运行

```powershell
# 安装可选依赖
.\.venv\Scripts\python.exe -m pip install -r requirements-llamaindex.txt

# 对比 48 条检索 + 6 条 RAG E2E
.\.venv\Scripts\python.exe scripts/evaluate_llamaindex.py --mode both --limit 48

# 应用内切换（默认 custom）
$env:RAG_BACKEND="llamaindex"
.\.venv\Scripts\python.exe start.py
```

测试：

```powershell
.\.venv\Scripts\python.exe -m unittest tests.test_llamaindex_backend -v
```

## 6. 面试一句话

> 我把 LlamaIndex 作为并行检索后端接进来：复用现有 616 个 chunk/向量建 `VectorStoreIndex`，用 `kb_document_id` 做权限元数据过滤，引用和支持性审查仍走自研的 GroundedAnswerService。48 条检索 Recall@10 100%，6 条 RAG E2E 6/6，默认后端不变。没有用 PGVectorStore，是因为它会降级主项目的 SQLAlchemy/asyncpg 版本。