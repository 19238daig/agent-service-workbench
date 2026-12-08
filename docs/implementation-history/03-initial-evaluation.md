# 第三步：第一批数据与评测

实施开始：2026-11-13；工程验收：2026-11-14。对应路线图第 03 步。

**工程和候选数据已就绪；“50 条人工金标准”验收仍待独立人工逐条复核。** 本次交付包含 10 份可追溯公开文档、94 条四任务候选、冻结清单、样本 Schema、数据库登记、评测命令、初始诊断报告及复核工作表。程序检查或模型结果不被标记为已完成的人工作业。

## 已完成的产物

| 内容 | 路径 |
| --- | --- |
| 10 份网上原始 PDF/HTML | `data/public-after-sales-v2/sources/` |
| 来源、版本、SHA-256、许可 | `data/public-after-sales-v2/source_manifest.json`、`licenses/` |
| 数据卡和划分说明 | `data/evaluation-agent-candidates-v1/README.md` |
| 94 条四任务候选 | `data/evaluation-agent-candidates-v1/{rag,intent,ticket_workflow,compliance}/` |
| 四任务 JSON Schema | `data/evaluation-agent-candidates-v1/schema.json` |
| 冻结清单 | `data/evaluation-agent-candidates-v1/manifest.json` |
| 50 条逐条复核工作表 | `data/evaluation-agent-candidates-v1/review/rag-review.md` |
| 来源校验、构建、登记和复核命令 | `scripts/manage_eval_data.py` |
| 初始评测命令 | `scripts/evaluate_initial_data.py` |
| 逐例测试报告 | `.local/evaluation/agent-eval-v1-test.json` |

v2 保留 v1 的 8 份文件原始字节，新增 [Zammad Find Tickets](https://user-docs.zammad.org/en/latest/basics/find-tickets.html) 与 [Zammad Macros](https://user-docs.zammad.org/en/latest/advanced/macros.html) 两份官方 HTML。两份文件均记录许可和抓取版本。没有将自编知识文件替代下载原文。中文 Zammad PDF 仍明确是 2020 历史版本。

当前在线知识索引为 `bge-v1-b8a610c0f59813b48ae97ca7323953e3`，10 份资料、453 个 1024 维片段；模型维持本地 BGE-M3 GGUF 和 bge-reranker-v2-m3。根目录 `.env` 的 `RAG_SOURCE_DIRECTORY` 指向 v2；日常启动不下载或重建资料。

## 数据与数据库

候选集共 94 条：RAG 50、意图 20、工单 12、合规 12。开发/验证/测试分别为 65/9/20；RAG 内部为 35/5/10。所有候选保持 `pending_human_review`，不冒充公开数据集自带金标签。

RAG 正例绑定原文定位短语、支持段落哈希、文档版本、文件页码/章节；不可回答样本没有伪造证据。相同证据章节以及条例 PDF/HTML 等效载体先分组，再分配数据划分。覆盖范围、局限和后续标注流程见数据卡。

新增数据登记到现有 `dataset_releases`、`dataset_samples`，第一次插入 94 条，第二次插入 0 条。旧 670 条合成开发样本未改写，总样本数为 764。评测标签没有登记到 `knowledge_documents`，建索引只读取公开原文目录和其来源清单。真实业务工单和订单不被评测用例覆写。

## 本轮诊断结果

本轮先固定候选标签、来源和划分，再运行测试子集；未根据结果调整阈值、提示词或测试标签。报告绑定数据清单哈希、当前索引、网关模型别名和检索参数，逐例记录错误及未运行项。

| 项目 | 本轮观测 | 口径 |
| --- | --- | --- |
| 纯向量定位 Recall@5 | 7/8，0.875 | 8 条可回答题，按来源与定位短语精确匹配 |
| 重排后定位 Recall@5 / @3 | 8/8，1.000 | 同一候选集，尚无人工金标签质量结论 |
| 无依据问题过滤 | 2/2 | 重排分数阈值后的检索过滤，不等于端到端正确拒答 |
| 真实意图分派 | 3/4 | 只评价最终分支；不外推 Macro-F1 或生产成功率 |
| 真实合规候选审查 | 3/3 | 本轮小样本，没有正式召回/误拒结论 |
| 工单测试子集 | 2 个仓储用例通过、1 个审批用例未运行 | 隔离 SQLite，未执行生产支付或审批 |
| 评测运行异常 | 0 | 失败分类和未运行项仍保留 |

工程验证另行记录：58 项后端回归测试通过；新版知识库的 10 个原文件经 HTTP 下载返回的 SHA-256 均与清单一致；2 轮真实模型问答仍正确经过知识分支与合规审查；重复建索引返回 `unchanged: true`，重复登记数据插入 0 条。它们验证工程行为，不替代人工标注质量。

意图未匹配题为 `intent-macro`：“我只想了解宏的风险，不要执行。”候选标签期望知识分支，模型以 0.35 置信度要求澄清。这道题没有明确“宏”的上下文，可能存在标注歧义，需由复核人判断；没有为了提高分数修改已冻结标签或重选测试题。

8 条生成类候选（版本/范围、文档注入）在当前 runner 中标为 `generation_only`，本轮测试子集没有这些类别。当前脚本不对它们伪造通过分数。之后需要受控上下文注入、回答事实与引用支持关系的独立复核。工单的真实认证、审批、幂等和 Agent 完整办理仍按后续步骤实现。

## 运行方式

```powershell
cd E:\smart-cs-multi-agent
.\.venv\Scripts\python.exe scripts/prepare_public_v2.py
.\.venv\Scripts\python.exe -m smart_cs.rag_cli index
.\.venv\Scripts\python.exe scripts/manage_eval_data.py build
.\.venv\Scripts\python.exe scripts/manage_eval_data.py validate
.\.venv\Scripts\python.exe scripts/manage_eval_data.py register
.\.venv\Scripts\python.exe scripts/manage_eval_data.py review-status
```

新运行环境先按第二步完成 PostgreSQL、Ollama 与本地 worker 配置。`prepare_public_v2.py` 会验证并复用原始快照；若缺失 v1 文件，先通过原下载器补齐。上游页面发生改变且不匹配既有哈希时必须取得历史版本或建立新语料版本，不能篡改清单来通过校验。

需要重新评测时，保留旧报告并指定新的输出文件：

```powershell
.\.venv\Scripts\python.exe scripts/evaluate_initial_data.py --split validation --output .local/evaluation/agent-eval-v1-validation-run01.json
.\.venv\Scripts\python.exe scripts/evaluate_initial_data.py --split test --live-models --output .local/evaluation/agent-eval-v1-test-run02.json
```

第一条只调用本地检索模型；未启用真实网关的意图/合规项标记为未运行。第二条会调用已配置的模型网关。模型错误只记录异常类型，不把密钥或供应商原始错误响应写入报告。输出文件已存在时先拒绝执行，避免覆盖报告或无必要地重复付费调用。

## 人工验收待办

1. 打开 `data/evaluation-agent-candidates-v1/review/rag-review.md`，逐条阅读链接原文与参考要点。
2. 检查问题是否明确、原文是否充分支持、是否需要多证据、是否误用历史版本、是否应拒答。
3. 按 `decision-format.json` 格式把真实决定、复核人、时间和当前标签哈希写入 `.local/evaluation/reviews-v1.jsonl`。样例文件不是批准记录。
4. 需要修改的题发布为新数据版本，再运行来源/划分校验和评测；50 条均完成有效批准后，人工金标准门槛才能通过。

后续正式评测还需扩大样本、增加按文档隔离的泛化测试及独立人工新题，补全类别覆盖；本轮小样本定位分数不能写成“真实客服准确率100%”。
