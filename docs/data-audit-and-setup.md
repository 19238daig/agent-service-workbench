# 客服数据来源审查与更新

## 换版前的本地数据

下表沿用各数据集的发布标识。现在的文件夹名称和实际位置见[数据目录导航](../data/README.md)。

| 数据 | 规模与来源 | 审查 |
| --- | --- | --- |
| `public-after-sales-v1` | 8 份公开原文件 | 历史语料快照。 |
| `public-after-sales-v2` | 10 份公开原文件，2 份 PDF 共 97 页、8 份 HTML；活动索引原有 453 个公开切片及 94 个私有切片 | 政府资料只有 2 种法规正文，其中《消费者权益保护法实施条例》同时保存为 PDF 和 HTML。其余 7 份是 Zammad 资料，包含 2020 年历史中文手册。覆盖偏向第三方工单软件。 |
| `synthetic-after-sales-v1` | 670 条 AI 编写或程序改写样本，含 500 条意图、120 条 RAG 和 50 条挑战样本；另有 12 份演示知识 | 可复现开发基线。真实用户表达覆盖为零。 |
| `agent-eval-v1` | 94 条候选：RAG 50、意图 20、工单 12、合规 12 | 独立人工复核 0 条，测试分集只有 20 条。 |
| `agent-eval-v2` | 2,100 条候选：意图 1,500、RAG 300、工单 100、合规 200 | 意图 150 个语义家族、RAG 175 个家族、合规 25 组。合成变体和已有测试契约适合工程回归，独立人工金标为 0。 |
| `agent-workflow-eval-v1` | 2 条验证、12 条测试 | 已有契约的合成流程。样本量不足以判断单 Agent 与多 Agent 的总体差异。 |
| `complex-after-sales-v1` | 6 份自制 PDF/HTML，58 个问题 | 解析、分块和定位的测试夹具。 |
| `order-fixtures-v1` / `ticket-fixtures-v1` | 14 张合成订单、3 张合成工单及 6 条事件 | 可用于测试权限、审批和状态转换。真实业务覆盖需要商家授权数据。 |
| `knowledge-imports` | 原文件快照和入库回执 | 保存公开、私有及草稿原件。活动检索范围以向量索引的成员清单为准。 |

项目问题主要是独立标注不足，以及知识库的领域覆盖偏离使用场景。旧版本仍用于复现历史报告和回归。知识库规模按不同原文和业务主题计算，评测规模按独立会话或场景计算。

## 新的公开知识版本

`public-after-sales-v3` 收录 8 份官方发布或官方转载的原件，覆盖退换货、消费者权益、平台义务、纠纷、快递和投诉举报。保留领域所需法规的官方版本。文件正文均来自上游，来源、发布日期或生效日期、文件大小和 SHA-256 见[来源清单](../data/public-after-sales-v3/source_manifest.json)。原件快照按现有仓库约定保存在被 Git 忽略的 `sources/` 目录。法规正文和网站页面素材的来源范围见[国家版权局《著作权法》第五条](https://www.ncac.gov.cn/xxfb/flfg/flfg_532/202103/t20210309_50530.html)。

本地活动索引已切换到 `public-after-sales-v3`。现有 1,115 个公开切片，并保留上一活动索引的 1 份私有文档及 94 个切片。用实际 PostgreSQL 和 FastAPI 路由核对了 8 份公开资料的目录、私有文档的所有者可见性和 7 个问题的检索与原文回链，同时校验了上一索引的回退条件。验证记录在 `.local/retrieval/public-v3-live.json`。这 7 个问题用于换版验收。

新环境先完成 PostgreSQL 迁移并启动现有本地模型，再使用下列命令。下载命令只接受与清单一致的原始字节。如果官方页面更新导致哈希变化，用已验证的本地原件快照迁移对应版本。

```powershell
.\.venv\Scripts\python.exe scripts/real_data.py download-knowledge
.\.venv\Scripts\python.exe scripts/prepare_public_ingestion.py --corpus data/public-after-sales-v3 --output .local/public-ingestion-v3-final --chunker structural
.\.venv\Scripts\python.exe -m smart_cs.ingestion.cli batch .local/public-ingestion-v3-final/manifest.json --publish
.\.venv\Scripts\python.exe -m smart_cs.rag_cli index --public-corpus public-after-sales-v3 --retain-indexed-nonpublic --activate
```

在已有环境执行换版时，`--retain-indexed-nonpublic` 只带入旧活动索引已有的非公开文档。正常重建继承公开版本，并按通常的发布状态和权限处理非公开资料。切换前可以去掉 `--activate` 暂存索引。`rag_cli indexes` 列出活动索引和历史索引。用 `rag_cli activate --index-id <目标索引> --expected-active <当前索引>` 切换已验证的版本。

## 新的真实离线数据

| 上游 | 本地核验 | 项目用途 |
| --- | --- | --- |
| CSDS，Lin 等，EMNLP 2021 | 10,701 段京东真实中文客服会话，277,399 个对话轮次，训练 9,101、验证 800、测试 800。会话 ID 跨分集无重叠。21,126 个上游人工撰写的问题摘要均能回链原始对话轮次。 | 比较客服对话的证据检索，参考人工摘要和关键轮次。上游话题字段需要按项目自己的任务和路由定义另行映射、复核。作者提供研究下载。商用及再分发许可未核实，原始会话只作本地离线评测。 |
| UCI Online Retail，Daqing Chen | 541,909 条真实英国零售交易明细，25,900 个票据 ID，其中 3,836 个取消票据，135,080 行缺客户 ID。上游许可 CC BY 4.0。 | 验证历史交易读取、分组和数据质量。来源采用英镑，没有本项目需要的支付回执、退款审批或工单状态。 |

原始数据放在 `.local/real-data-v1/raw/`，由[数据清单](../data/offline-csds-uci-v1/manifest.json)固定来源和哈希。公开知识库只使用官方原文。原始会话和交易也不写入业务订单、工单或用户表。

```powershell
.\.venv\Scripts\python.exe scripts/real_data.py download
.\.venv\Scripts\python.exe scripts/real_data.py audit
.\.venv\Scripts\python.exe scripts/real_data.py evaluate-csds --split test
```

CSDS 的本地 BM25 基线在 800 段测试会话的 1,517 个人工问题上，前 5 项至少命中一个标注轮次的结果为 1,442 / 1,517，轮次级召回为 2,077 / 2,566。这个结果只测同一会话内原文定位。知识回答、意图路由、工单审批和合规仍需各自的标注与验证。

[CSDS 论文](https://aclanthology.org/2021.emnlp-main.365/) · [CSDS 作者下载页](https://github.com/xiaolinAndy/CSDS) · [UCI Online Retail](https://doi.org/10.24432/C5BW33)
