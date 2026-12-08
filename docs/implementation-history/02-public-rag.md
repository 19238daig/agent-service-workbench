> 后续入口变更：第十二步起，索引从已发布的数据库规范切片构建，旧 `index --sources` 入口已分离。已有库直接重建；新库先原生文件入库。最新命令见 [第十二步实施记录](12-dense-retrieval.md)。以下保留第二步历史实施记录。

# 第二步交付：保存基线与公开原始文档 RAG

实施日期：2026-11-13。

后续第三步已把当前知识快照扩展为 v2（10 份文件、453 片段），并建立首批候选评测；本页保留第二步的 B0 与 v1 历史交付记录。当前资料路径和评测状态见 [第三步实施记录](03-initial-evaluation.md)。

实施路线图第 02 步的任务是保存可运行的 B0 基线。本次同时落实用户追加的要求：知识库从网上下载真实 PDF、HTML，使用本地 BGE-M3 向量模型与 BGE 重排模型。这个交付不表示路线图全部 28 步已经完成。

## 1. 已保存的 B0 基线

| 项目 | 位置或标识 |
| --- | --- |
| 基线分支 | `baseline/phase-one-20261113-171948` |
| 基线提交 | `0b4851bed69683325bf18996dd493bb58905ac34` |
| 当前开发分支 | `feature/local-bge-rag-20261113-171948` |
| 本地备份 | `.local/baselines/B0-phase-one-20261113-171948/` |
| 精确源码字节 | `source.zip`，127 个文件，各文件 SHA-256 见 `manifest.json` |
| 数据库备份 | `database.dump`，PostgreSQL custom 格式，SHA-256 见清单 |
| 历史报告 | 备份目录中的 `reports/`，包含数据、数据库、模型与工作流验证记录 |

备份不包含 `.env`、`.venv` 或模型密钥；记录的是网关模型别名，不保证外部服务未来输出完全一致。Redis 与进程内图状态不是可靠的会话快照。数据库备份仅保存在本机，不能当作公开发布的源码附件。

复现基线时，把 `source.zip` 解压到一个新的独立目录，先按清单校验每个文件的 SHA-256，再创建自己的虚拟环境，安装 `requirements.lock.txt`，复制 `.env.example` 并配置密钥。在该目录运行：

```powershell
.\.venv\Scripts\python.exe -m pip install -e . --no-deps
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
cd frontend
npm ci
npm run build
npm run test:e2e
```

数据库复现应恢复到**新建的空数据库**，让该副本的 `DATABASE_URL` 指向它；不能把旧备份直接覆盖当前业务库。`pg_restore --list database.dump` 可先只读检查归档。若只需要合成初始数据，可使用基线目录的 `foundation prepare` 重建，而不是恢复运行中的数据库。当前版本已有新增 chunk 版本，不能直接降级迁移来压平这些记录。

## 2. 实际下载的知识来源

原文件目录：`data/public-after-sales-v1/sources/`。

| 原文件 | 内容与来源 | 格式 |
| --- | --- | --- |
| `consumer_protection_regulation.pdf` | [司法部：消费者权益保护法实施条例](https://xzfg.moj.gov.cn/law/download?LawID=1708&type=pdf) | 原始 PDF，15 页 |
| `consumer_protection_regulation.html` | [中国政府网：同一条例](https://app.www.gov.cn/govdata/gov/202403/19/513111/article.html) | 原始 HTML |
| `seven_day_returns.html` | [中国政府网：网络购买商品七日无理由退货暂行办法](https://www.gov.cn/zhengce/zhengceku/2020-11/03/content_5557118.htm) | 原始 HTML，2020 修订文本快照 |
| `zammad_user_zh_archived.pdf` | [Read the Docs：Zammad 中文用户手册](https://app.readthedocs.org/projects/zammad-user-documentation-chinese/downloads/pdf/latest/) | 原始 PDF，82 页，文件注明 2020-09-09 |
| `zammad_ticket_basics.html` | [Zammad Ticket Basics](https://user-docs.zammad.org/en/latest/basics/ticket-basics.html) | 原始 HTML |
| `zammad_create_tickets.html` | [Zammad Create Tickets](https://user-docs.zammad.org/en/latest/basics/create-tickets.html) | 原始 HTML |
| `zammad_ticket_actions.html` | [Zammad Ticket Actions](https://user-docs.zammad.org/en/latest/advanced/ticket-actions.html) | 原始 HTML |
| `zammad_knowledge_base.html` | [Zammad Knowledge Base](https://user-docs.zammad.org/en/latest/extras/knowledge-base.html) | 原始 HTML |

合计 8 份原文件，2 份 PDF 共 97 页，6 份 HTML。JSON 只保存来源清单和元数据，正文直接从这些原文件提取。相同条例的 PDF 与 HTML 是两个载体，不能据此声称有 8 个完全独立的知识主题。

本轮最终发布的索引为 `bge-v1-450f96749b2719554fb82b41b2d2f956`，含 436 个 1024 维向量片段。

每份来源在 `data/public-after-sales-v1/source_manifest.json` 中记录原链接、重定向链接、发布方、版本、抓取时间、SHA-256、文件大小及许可。Zammad 保留上游 AGPL-3.0 许可，副本在 `licenses/ZAMMAD-LICENSE.txt`；不能因项目代码采用 MIT 就把第三方材料一并改标为 MIT。官方法律文本与网页美术、脚本等资源的权利范围分别记录。

下载是公开资料的时间快照。中文手册明确标为历史资料；`effective_from` 在旧表中兼容存储资料日期，不能把网页日期或手册发布日期直接解释为法律生效日期。适用范围以来源版本与原文为准。法律参考不构成个案裁决，Zammad 手册不表示本项目已实现该软件的所有功能。

下载器不会把抓取失败页面替换成自编知识，也不会静默覆盖已有快照。已存在 manifest 时，缺失文件可按原链接补下，但必须与既有 SHA-256 一致；上游内容改变则要求取得历史版本或发布新语料版本。原始下载目录在 Git 中忽略，清单、许可和下载脚本保留，避免无意发布第三方网页资源。

原 `synthetic-after-sales-v1` 的 670 条标注样本和种子订单/工单保持冻结，用于工程开发与基线。此前自制的 `complex-after-sales-v1` 文件仅保留为解析夹具，**没有进入当前公开知识索引**。当前在线索引只允许 `consumer_reference`、`helpdesk_reference`，旧合成知识记录保留但标记 `archived_demo`。

[JDDC 2.1](https://github.com/hrlinlp/jddc2.1) 属于对话数据集，官方要求申请访问。本次没有获得和导入该数据，也没有把合成问答标成 JDDC 或其他公开行业数据集。对话语料适合后续意图与对话评测，业务规则知识库仍应以可追溯文档为依据。

## 3. 当前检索链路

```mermaid
flowchart LR
    A[网上原始 PDF / HTML] --> B[SHA-256 与来源校验]
    B --> C[按页 / 章节 / 条款 / 表格解析]
    C --> D[本地 tokenizer 控制长度]
    D --> E[BGE-M3 相邻语义切分]
    E --> F[BGE-M3 1024 维向量]
    F --> G[PostgreSQL pgvector 版本化索引]
    Q[用户问题] --> H[意图路由与 Supervisor]
    H --> I[知识 Agent：召回 20 条]
    G --> I
    I --> J[本地 BGE Reranker]
    J --> K[最多 3 条证据生成回答]
    K --> L[合规 Agent 审查]
    L --> M[React：回答与原文件引用]
```

这里的“切分”没有单独的 BGE 切分生成模型：先保留结构边界，以本地 tokenizer 控制片段长度，再用 BGE-M3 相邻向量相似度决定合并边界。页码、章节或表格类型变化时强制分段。当前参数为最大 360 token、最小合并阈值 100 token、相似度 0.65，是工程初值，尚未通过正式验证集调优。PDF 页码按文件从 1 开始计数，可能与纸面印刷页码不同。

HTML 去除脚本、导航和表单，保留正文、条款、列表及表格；包含提前结束 HTML 标签的政府页面已增加回归用例。PDF 提取文字和可识别表格，保留页码。纯扫描 PDF 会明确提示需要 OCR；混合扫描页会记录 `unprocessed_pages`，当前未实现 OCR、复杂表格语义恢复或图像问答。

索引先在事务外完成解析、向量生成，再在数据库事务中发布完整版本。原文件校验失败或模型失败时，旧索引不被替换。相同来源和模型摘要重复执行会返回 `unchanged: true`。启动时校验向量模型摘要，防止换模型后复用不匹配向量。

在线检索使用 pgvector 精确余弦距离，目前没有 HNSW 或混合检索性能指标。重排阈值 0.10 只是试运行设置，分数不是已校准的正确概率；证据不足时返回缺少依据的答复。首轮问题不调用聊天模型改写，多轮根据历史按需改写。当前引用列表展示所用证据，并未完成逐句断言与引用支持率的正式评测。

## 4. 本机模型与环境

| 用途 | 本机实际配置 |
| --- | --- |
| 主程序 | 根目录 `.venv`，FastAPI / LangGraph / SQLAlchemy / pgvector |
| 向量和语义边界 | `E:\RAG models\Embedding model\bge-m3-f16.gguf`，1024 维 |
| GGUF 服务 | 已安装 Ollama，项目专用地址 `127.0.0.1:61535`，别名 `smart-cs-bge-m3` |
| 重排 | 本地 `bge-reranker-v2-m3` 完整 Transformers snapshot |
| GPU worker | 已存在的 `D:\conda_envs\dl\python.exe`，CUDA 可用，FP16 |
| 重排与 tokenizer 地址 | `127.0.0.1:61536` |

使用已有 GPU 环境运行独立 worker，主程序仍使用根目录虚拟环境；没有复制或下载大模型权重到根虚拟环境。worker 使用本地文件加载、`trust_remote_code=False`。依赖示例见 `requirements-rag-worker.txt`；换电脑时需要重新设置模型、Ollama 和 GPU Python 路径，不能只复制本机 `.env`。

四个业务 Agent 的聊天模型绑定维持既有配置：意图/工单为 `deepseek-v4.1-flash`，知识生成 `gemini-3.8-flash`，合规 `glm-5.3`。这些是网关别名；BGE 两个模型负责本地检索，不替代四 Agent 的所有聊天模型。

## 5. 运行和查看

日常双击根目录 `启动智能客服.cmd`，启动器检查数据库和本地检索服务，再打开聊天页 `http://127.0.0.1:8000/`。`.env` 与 `.venv` 都保留在项目根目录。

首次准备或重新验证：

```powershell
cd E:\smart-cs-multi-agent
.\.venv\Scripts\python.exe -m smart_cs.foundation prepare --start-services
.\.venv\Scripts\python.exe scripts/download_public_knowledge.py
.\.venv\Scripts\python.exe -m smart_cs.rag_cli start-models
.\.venv\Scripts\python.exe -m smart_cs.rag_cli index
.\.venv\Scripts\python.exe -m smart_cs.rag_cli status
.\.venv\Scripts\python.exe scripts/verify_public_rag.py
```

下载和建索引成功后才启用 `.env` 的 `RAG_ENABLED=true`。普通启动不重新下载文件或重建全部索引。模型日志在 `.local/rag/`。服务不可用时记录错误，不用随机向量或虚构知识填充结果。

查看方式：

- 原文件：`data/public-after-sales-v1/sources/`，可直接打开 PDF 或 HTML。
- 来源与许可：该目录上一级的 `source_manifest.json`、`README.md`、`licenses/`。
- 文档接口：`GET /api/knowledge/documents`。
- 原文件接口：`GET /api/knowledge/documents/{document_id}/file`。PDF 可打开并跳转文件页码；HTML 作为文本附件下载，避免执行网页脚本。
- 数据和索引概览：`GET /api/foundation`。
- 聊天：询问“自动续费应何时提醒？”、“哪些商品不适用七日无理由退货？”或“Zammad 历史中文手册如何描述工单合并？”。回复下方显示参考原文件，协作面板显示本地向量、重排模型与召回数量。

## 6. 验证和后续边界

回归检查覆盖原有四条路由、异步检索、真实 PDF 页码、HTML 正文与条款、结构分段、向量形状、文件读取边界及浏览器引用展示。真实 PostgreSQL 检查在隔离 schema 中执行迁移、重复种子和跨连接持久化，不清空当前业务数据。

`scripts/verify_public_rag.py` 的 5 个例子是工程冒烟检查，由实现者编写，检查来源/页码或无关问题过滤，不能作为人工金标准的 Recall、准确率或上线质量结论。正式 300 条 RAG 评测、独立人工复核、混合召回消融、权限认证、审批幂等与可靠恢复仍需按后续路线图实施。

详细运行证据在 `.local/rag/`：`index-report.json`、`public-retrieval-verification.json`、`public-http-verification.json`、`unittest.log` 及浏览器截图。基线报告与本轮报告分开保存。

本次验收：50 项后端测试、9 项浏览器测试通过；真实 PostgreSQL 隔离迁移及持久化检查通过；5 个来源定位/越域检索冒烟检查通过；2 个真实模型 HTTP 问答通过，8 个原文件经 HTTP 返回的字节哈希均与下载清单一致；重复建索引返回 `unchanged: true`。两次 HTTP 问答本次耗时约 21 秒和 16 秒，仅为本轮观测，不是 p95 性能指标。
