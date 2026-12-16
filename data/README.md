# 数据目录与数据库位置

项目根目录为 `E:\smart-cs-multi-agent`。当前应用使用 `public-after-sales-v3`，活动索引含 8 份公开原文的 1,115 个切片，以及 1 份按账号授权的私有文档的 94 个切片。真实客服会话和交易明细供离线评测与数据检查。换版过程见[数据审查与新版使用说明](../docs/data-audit-and-setup.md)。

## 文件夹索引

按名称查找时，`public-after-sales-*` 是公开知识版本，`offline-*` 是真实离线数据清单，`evaluation-*` 是评测，`fixtures-*` 是开发和测试样例。目录名称与数据库里已有的版本标识分别记录。

| 相对项目根目录的位置 | 类型与用途 |
| --- | --- |
| [`data/public-after-sales-v3/`](public-after-sales-v3/README.md) | **当前公开知识库**。`sources/` 存放实际使用的 8 份官方 HTML、PDF，`source_manifest.json` 记录来源、版本、生效日期和哈希。 |
| [`data/knowledge-imports/`](knowledge-imports/README.md) | **入库原件仓库**。`blobs/` 按 SHA-256 存放导入的原件，包括当前知识、私有资料和历史资料。具体可检索成员由 PostgreSQL 的活动索引决定。 |
| `data/public-after-sales-v1/`、`data/public-after-sales-v2/` | **历史知识库**。分别为 8 份和 10 份公开原件，供复现历史结果与回退。 |
| [`data/offline-csds-uci-v1/`](offline-csds-uci-v1/README.md) | **真实离线数据清单**。`manifest.json` 记录 CSDS 和 UCI Online Retail 的下载地址、文件大小和哈希。 |
| `.local/real-data-v1/raw/` | **真实离线数据文件**。`csds-train.json`、`csds-val.json`、`csds-test.json` 为 10,701 段中文客服会话的三个分集。`online-retail.csv` 为 541,909 行真实交易明细。 |
| `.local/real-data-v1/` | **检查结果**。`audit.json` 是数据审查结果，`csds-test-bm25.json` 是离线评测报告。`knowledge-candidates/` 是知识来源筛选时的暂存目录。 |
| `data/fixtures-synthetic-after-sales-v1/` | **合成开发集**。670 条意图、RAG 和挑战样本，另有 12 份演示知识。 |
| `data/evaluation-agent-candidates-v1/`、`data/evaluation-agent-candidates-v2/` | **历史评测候选集**。分别为 94 条和 2,100 条，用于意图、RAG、工单、合规的回归。 |
| `data/evaluation-workflow-comparison-v1/` | **工作流对照集**。2 条验证、12 条测试，均为合成业务契约。 |
| `data/fixtures-document-parser-v1/` | **解析测试夹具**。6 份自制 PDF/HTML 和 58 个问题。 |
| `data/fixtures-demo-orders-v1/`、`data/fixtures-demo-tickets-v1/` | **业务演示样例**。14 张合成订单、3 张合成工单及 6 条工单事件。 |
| `.local/public-ingestion-v3-final/`、`.local/ingestion/`、`.local/retrieval/` | **导入清单、入库回执和检索验证**。公开原件以 `data/public-after-sales-v3/sources/` 为准。 |

## PostgreSQL 运行数据

本机 PostgreSQL 的 `smart_cs` 数据库已通过连接检查。Windows 上的应用通过 `127.0.0.1:55432` 访问。物理数据由 Docker 数据卷 `smart-cs-foundation_postgres_data` 保存，挂载到容器中的 `/var/lib/postgresql`。其中存放业务表、已登记的评测样本、知识文档元数据、切片和向量。`migrations/` 保存数据库结构变更脚本，`.local/database/` 保存数据库验收报告。

以下章节保留各历史阶段的结果和口径。

## 第二版公开知识库（历史基线）

`public-after-sales-v2/sources/` 存放实际从网上下载的 2 份 PDF（97 页）与 8 份 HTML。`source_manifest.json` 逐份保存链接、发布方、原文件 SHA-256、抓取时间、版本和许可。第二版索引使用这些公开资料。v1 保留 8 份文件快照。

`evaluation-agent-candidates-v1/` 是第三步建立的 94 条候选，包含 RAG 50、意图 20、工单 12、合规 12。格式、分组和复核说明见该目录 README。50 条 RAG 目前仍待逐条人工审核。

具体文件、许可和复现步骤见 [公开文档 RAG 说明](../docs/implementation-history/02-public-rag.md)。中文 Zammad PDF 为 2020 历史版本，政府文本为指定版本快照。`fixtures-document-parser-v1/` 存放自制的解析测试文件。

## 冻结的合成开发集

发布版本：`synthetic-after-sales-v1`。所有样本由 AI 编写场景与标签并通过程序生成变体，**未经独立人工标注复核**，不包含真实用户记录，不是公开行业基准。用于建立可复现的工程、训练和评测流程。

| 数据 | train | validation | test | challenge |
| --- | ---: | ---: | ---: | ---: |
| intent：10 类意图 | 350 | 50 | 100 | — |
| rag：12 份演示资料的问答 | 72 | 24 | 24 | — |
| safety_workflow：对抗与业务边界 | — | — | — | 50 |

共 670 条带标签样本，另有 12 份知识文档。intent 每类 10 个语义场景组，每组 5 个改写；按组 7/1/2 划分。RAG 以问题为组，问题的改写不跨集合；检索资料可被测试读取，问题、标准答案与标签不进入在线知识库。

`multi_intent` 与部分挑战案例标注 `capability_status=planned`，用于后续回归，不能视为当前已通过。意图标签中的 expected_route 是预期业务路由，不是所有情况下均可直接交给原始意图模型的 suggested_agent 字段。

目录中的 `manifest.json` 包含来源、划分方法、文件 SHA-256 与计数。已发布版本不可静默覆写；内容变化需要新版本。MIT 仅适用于本项目自编合成资产，不代表获得其他平台政策或客户数据授权。

```powershell
.\.venv\Scripts\python.exe -m smart_cs.foundation build-data
.\.venv\Scripts\python.exe -m smart_cs.foundation validate-data
.\.venv\Scripts\python.exe scripts/train_intent_baseline.py
```

最后一条训练字符 TF-IDF + 逻辑回归基线，不调用付费模型，不微调大模型，不自动替换线上四 Agent。只用验证集选择参数，再评价冻结测试集；报告位于 `.local/training/`。模型文件仅限可信本地使用，服务端不会读取用户上传的 joblib/pickle。

分组和精确文本检查可以发现直接泄漏，不能证明语义近重复完全不存在；所有分数仅描述本合成集合。后续需增加独立人工问题、真实脱敏样本与更大冻结评测集。

数据库将标签写入 `dataset_samples`，将知识文档与切片分别写入 `knowledge_documents` 和 `knowledge_chunks`。第一阶段使用词项检索，向量当时尚未计算。


## 第八步订单业务样例

[order-fixtures-v1/orders.json](fixtures-demo-orders-v1/orders.json) 包含 14 张合成订单及固定时刻的规则预期，[清单](fixtures-demo-orders-v1/manifest.json) 固定文件 SHA-256。用于订单事实查询、申请条件与权限验证，不作为 RAG 知识或人工金标准。入库、场景和接口见 [第八步实施记录](../docs/implementation-history/08-orders.md)。


## 第九步工单业务样例

[ticket-fixtures-v1](fixtures-demo-tickets-v1/README.md) 说明三条固定合成工单与六条事件，权威定义在 `src/smart_cs/ticket_fixtures.py`。它们用于归属、分派、状态和持久化演示，不是真实请求或 RAG 文档。


## 通用原生文件入库（第十一步）

`knowledge-imports/blobs/<SHA-256>/source.*` 保存通用入库流程的不可变原文件快照，正文支持 Markdown、TXT、文本 PDF 和 HTML。`.local/ingestion/acceptance/manifest.json` 只是来源/权限/版本与文件路径清单，正文来自已下载的网上原始 PDF/HTML，不由 JSON 制作。新增 169 个切片保存在 PostgreSQL；在线索引仍为原有 453 块。默认导入草稿，发布和索引接入分开处理。

查看：`.\.venv\Scripts\python.exe -m smart_cs.ingestion.cli list`，再用 `show <document_id>` 查看原文件路径与切片定位。详见 [原文件目录说明](knowledge-imports/README.md) 和 [第十一步实施记录](../docs/implementation-history/11-ingestion.md)。


## 通用切片索引接入（第十二步）

第十二步完成时的活动索引有 547 块，其中公开语料 453 块、customer-a 私有 HTML 验收副本 94 块。检索按权限与生效期、版本先过滤再排序。新库可用 `scripts/prepare_public_ingestion.py` 生成原始 PDF/HTML 导入清单。详见 [第十二步记录](../docs/implementation-history/12-dense-retrieval.md)。

## 引用回答与 B1（第十三步）

冻结知识语料和评测标签保持原样。首轮 50 个 RAG 候选的真实模型逐例结果保存在 `.local/evaluation/b1-first-20261114/`；`review/claim-review.csv` 有 48 条回答陈述及逐字原文，人工判断字段留空，`review/failures.md` 保留 20 例失败/待复核记录。它们不作为在线知识或已通过人工复核的金标准。已认证用户可通过 `GET /api/knowledge/documents/{document_id}/chunks/{chunk_id}` 查看有权访问的真实版本切片与定位。详见 [第十三步记录](../docs/implementation-history/13-grounded-rag.md)。

## agent-eval-v2 冻结候选

[数据卡](evaluation-agent-candidates-v2/README.md)、[标注规范](evaluation-agent-candidates-v2/ANNOTATION.md)、[冻结清单](evaluation-agent-candidates-v2/manifest.json)。共2100条：意图1500、RAG300、工单可执行契约100、合规200。相同场景改写不是独立样本。

逐条复核：[意图](evaluation-agent-candidates-v2/review/intent.md)、[RAG](evaluation-agent-candidates-v2/review/rag.md)、[工单](evaluation-agent-candidates-v2/review/ticket_workflow.md)、[合规](evaluation-agent-candidates-v2/review/compliance.md)。用户后续独立复核；当前人工金标准数为0。

新样本只登记dataset表，题目、答案、标签和复核文档不得导入知识库或作验证/测试提示词示例。原v1保持不变。

## LLM Wiki 种子评测集

[`evaluation-wiki-v1/`](evaluation-wiki-v1/README.md) 是独立于冻结 48/14 条数据的 3 个手写主题样例与 6 条种子用例，`manifest.json` 固定文件哈希与引文校验。仅用于阶段①离线 A/B/C 诊断，未经独立人工复核，不是金标；题目与标签不得进入知识库或编译输入。运行方式见 `docs/deployment.md` 的“LLM Wiki 主题页”章节。
