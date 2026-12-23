# 检索实验：精确余弦 vs HNSW

> 目的：回答"为什么用 pgvector 精确检索，不上 Milvus/HNSW？"——用数据，而不是"数据量小"。
> 对应 JD 关键词：RAG、向量检索、性能取舍。

## 1. 实验设计

- 数据：当前 active index 的 **616 个 1024 维向量**（BGE-M3，公开售后知识库）；
- 环境：PostgreSQL 18 + pgvector，TEMP 表 + HNSW 索引，**不修改生产表和默认检索路径**；
- 查询：48 个索引内向量作为查询（`--query-source chunks`），避免依赖本地 embedding 服务；也支持 `--query-source bge` 用测试问题实时编码；
- 对照：
  - 精确余弦：`SET LOCAL enable_indexscan=off`，`ORDER BY embedding <=> query LIMIT 10`；
  - HNSW：`m=16, ef_construction=64`，`ef_search=40/80`；
- 指标：Recall@5、Recall@10（与精确 Top-10 的交集）、p50/p95、构建时间、索引大小。

## 2. 结果（2026-12-07）

| ef_search | Recall@5 | Recall@10 | 精确 p95 (ms) | ANN p95 (ms) |
|---:|---:|---:|---:|---:|
| 40 | 100.00% | 100.00% | 9.509 | 9.249 |
| 80 | 100.00% | 100.00% | 9.509 | 9.201 |

- 向量数：616
- HNSW 构建：134.5 ms
- 索引大小：4.70 MiB
- 查询数：48；Top-K：10

## 3. 结论

1. **在当前数据量下，HNSW 没有带来可测的延迟收益**（p95 9.25 vs 9.51 ms，差异在噪声范围）。
2. **Recall 100%**：616 个向量的规模下，HNSW 与精确排序结果一致。
3. **因此默认继续使用精确余弦**：实现简单、无索引维护成本、无召回损失；这与现有架构文档的声明一致。
4. **什么时候再上 ANN**：向量到百万级、精确查询 p95 明显上升、或需要多租户过滤下的低延迟时；届时用同一脚本复测，并补 filtered-ANN（先过滤再检索）的召回。

> 这是一个"负结果"：没有证明 HNSW 更好。它同样有价值——面试时可以明确说"我测过，当前规模不值得引入额外复杂度"。

## 4. 复现

```powershell
# 采样索引内向量作为查询（不依赖 embedding 服务）
.\.venv\Scripts\python.exe scripts/evaluate_ann.py --limit 48 --query-source chunks --ef 40,80

# 用真实测试问题编码（需要本地 BGE 服务）
.\.venv\Scripts\python.exe scripts/evaluate_ann.py --limit 48 --query-source bge --ef 40,80
```

报告写到 `.local/ann/<timestamp>/`，汇总见 [retrieval-ann-summary.json](retrieval-ann-summary.json)。

## 5. 局限

- 查询向量取自索引本身，用于比较精确检索与 HNSW 的索引结构与延迟差异；端到端检索质量见其他报告；
- 只比较了向量排序，没有应用文档权限/版本过滤；生产路径的过滤会让 ANN 的收益进一步复杂化；
- 单机、单次运行，未做并发压测；
- 616 个向量远小于生产规模，结论不能外推到百万级。

## 6. 面试一句话

> 我在 616 个 BGE-M3 向量上对比了 pgvector 精确余弦和 HNSW（ef_search 40/80），Recall@10 都是 100%，p95 从 9.5ms 到 9.2ms，差异在噪声内。所以我继续用精确检索，不为当前规模引入索引维护和召回风险；等数据到百万级再用同一脚本复测。
