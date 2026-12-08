# 第十一步：同步 / 命令行知识入库

本步骤将文件解析与在线向量索引构建分开，增加通用 `IngestionPipeline`。正文来自原始 Markdown、TXT、文本 PDF、HTML 文件；JSON 仅用于声明来源、权限、版本和导入清单，不作为替代知识正文。

## 1. 完成内容

| 环节 | 当前实现 |
| --- | --- |
| 输入 | Markdown `.md`、UTF-8 TXT、文本 PDF；保留原有 HTML/HTM 支持 |
| 解析 | Markdown 标题/正文/代码块/表格，TXT 行号，PDF 页码/标题/表格，HTML 正文/标题/锚点/表格 |
| 清洗 | Unicode NFC、BOM/零宽字符/控制字符清理、换行规范化、结构范围内相同块去重；HTML 移除脚本、样式、导航等 |
| 分块 | 默认按结构边界与字符长度切分，支持重叠；可选本地 BGE-M3 语义分块 |
| 原文件 | SHA-256 内容寻址的不可变快照，复制后解析，不读取后续被修改的输入路径 |
| 去重 | 来源＋版本＋权限范围唯一，原文件 SHA-256＋版本＋权限范围唯一；并发导入只产生一份文档和切片 |
| 版本 | 同版本内容、元数据或解析/分块配置变化时拒绝覆盖，要求声明新版本 |
| 权限 | public/support/admin/private；私有文档必须关联存在的用户，其他范围不得填写 owner |
| 提交 | 文档、所有切片和入库回执在同一事务中提交；失败不留下半份可查询文档 |
| 发布 | 默认草稿；通过显式 `publish` 或 `--publish` 发布；同原文件在同权限范围已发布时拒绝重复发布 |
| 观测 | JSON 报告记录原文件哈希、块数、切片数、配置及文档 ID；不会输出驱动/解析器的原始异常正文 |

现有在线 BGE 向量索引保持不变。新导入切片的 `embedding_status=pending`，不会自动生成检索向量或切换在线索引。BGE 语义分块时使用的向量用于判断分块边界，不等于已经建立检索索引。后续第十二步负责将通用入库文档接入版本化向量索引。Reranker 属于检索链路，入库时不执行重排序。

## 2. 代码与数据库

- `src/smart_cs/ingestion/pipeline.py`：`IngestionPipeline`、快照、幂等、事务、发布。
- `src/smart_cs/ingestion/preparation.py`：同步解析、清洗、可定位分块。
- `src/smart_cs/ingestion/parsers.py`：原生格式解析；修复 Markdown 标题紧邻正文时丢正文、TXT 的 `#` 被误当标题，以及 PDF 英文换行粘词。
- `src/smart_cs/schemas/ingestion.py`：文档元数据与分块配置契约。
- `src/smart_cs/ingestion/cli.py`：独立命令行入口；`scripts/ingest_knowledge.py` 提供同等脚本入口。
- `migrations/versions/0009_knowledge_ingestion.py`：新增 `knowledge_ingestions` 回执表和 `knowledge_chunks.locator` JSON 列。

继续复用 `knowledge_documents` 和 `knowledge_chunks`；原有文档、切片、向量、业务记录和图检查点不重写。历史切片的 `locator` 保持 NULL，不伪造原文行号。

回执保存来源键、版本、权限指纹、原文件 SHA-256、配置/元数据指纹与文档 ID。文档正文和切片保存清洗后的内容，文档元数据保留发布机构、来源链接、许可、生效时间、原文件名、原文/清洗正文哈希与解析配置。

默认分块的定位信息包含原始块编号、归一化块内字符范围、Markdown/TXT 原文行范围；PDF 包含真实页码；HTML 保留可用的原始锚点。BGE 语义分块可能合并多个段落，明确标为 `precision=page_heading`，并保留候选块/行范围，不将其冒充精确字符定位。所有定位同时关联原文件哈希和文档版本。

## 3. 使用方法

以下命令在 `E:\smart-cs-multi-agent` 执行，继续使用根目录 `.venv`、`.env`。没有新增依赖包或模型密钥。

```powershell
# 已有环境升级：启动脚本会执行数据库准备；手工准备可运行：
.\.venv\Scripts\python.exe -m smart_cs.foundation prepare --start-services

# 查看通用入库文档，不包含旧版公开语料索引的历史条目：
.\.venv\Scripts\python.exe -m smart_cs.ingestion.cli list
```

为待导入原文件准备元数据，例如 `policy.metadata.json`。以下是填写格式示例，机构、许可和日期应替换为文件真实信息：

```json
{
  "source_key": "after-sales-policy",
  "title": "售后政策",
  "version": "v1",
  "domain": "consumer_reference",
  "access_scope": "public",
  "owner_id": null,
  "effective_from": "2026-01-01",
  "source_type": "business_document",
  "publisher": "实际发布机构",
  "license": "实际使用许可"
}
```

可选 `source_url` 记录公开 HTTP(S) 来源，不会抓取该 URL；带凭证的链接会被拒绝。可选 `expected_sha256` 校验预期原文件。私有文档使用 `access_scope=private`，并填写真实 `owner_id`。

```powershell
# 离线预检：默认不连接数据库或模型，不保存正文快照，不发布。
.\.venv\Scripts\python.exe -m smart_cs.ingestion.cli inspect "E:\资料\policy.pdf" --metadata "E:\资料\policy.metadata.json"

# 导入为草稿：默认结构分块，无模型服务也能完成。
.\.venv\Scripts\python.exe -m smart_cs.ingestion.cli --report .local/ingestion/manual-import.json import "E:\资料\policy.pdf" --metadata "E:\资料\policy.metadata.json"

# 使用本地 BGE-M3 语义分块；先确保本地模型服务已启动。
.\.venv\Scripts\python.exe -m smart_cs.rag_cli start-models
.\.venv\Scripts\python.exe -m smart_cs.ingestion.cli import "E:\资料\policy.pdf" --metadata "E:\资料\policy.metadata.json" --chunker bge-semantic

# 查看文档、全部前 200 个切片的定位；指定 --chunk 返回该切片正文。
.\.venv\Scripts\python.exe -m smart_cs.ingestion.cli show <document_id>
.\.venv\Scripts\python.exe -m smart_cs.ingestion.cli show <document_id> --chunk <chunk_id>

# 本地操作者明确发布草稿；默认导入不会做这一步。
.\.venv\Scripts\python.exe -m smart_cs.ingestion.cli publish <document_id>
```

`--options settings.json` 可指定分块参数；默认结构模式为 `max_chars=1000`、`overlap_chars=100`。BGE 模式默认为 `max_tokens=360`、`min_tokens=100`、`semantic_threshold=0.65`。更改参数或本地语义模型身份后，原版本不可覆盖，应使用新版本。

这些是持有本地数据库配置的可信操作者命令，不是用户聊天工具或对外上传 API。命令行不接收模型提供的身份作为授权；此阶段没有开放 Agent 知识发布，也没有提供浏览器上传管理页面。

## 4. 批量导入

批量清单格式如下。`file` 为清单目录或子目录内的原生文件；不允许越出清单目录读取文件。`metadata` 字段与单文件导入相同。

```json
{
  "documents": [
    {
      "file": "sources/policy.pdf",
      "metadata": {
        "source_key": "after-sales-policy",
        "title": "售后政策",
        "version": "v1",
        "domain": "consumer_reference",
        "access_scope": "public",
        "effective_from": "2026-01-01",
        "source_type": "business_document",
        "publisher": "实际发布机构",
        "license": "实际使用许可"
      },
      "options": { "chunker": "bge-semantic" }
    }
  ]
}
```

```powershell
.\.venv\Scripts\python.exe -m smart_cs.ingestion.cli --report .local/ingestion/batch-result.json batch "E:\资料\manifest.json"
```

先验证清单所有元数据，再逐文件导入。事务单位是单文档；中途失败会报告已成功条目并退出非零状态，前面已提交的文档保留。修复后重跑，已成功文件按幂等规则复用。相同内容与权限的文件别名会返回原文档的来源键，避免复制发布；不同权限范围的副本保持独立。

## 5. 本机实际文件在哪里

本次验收直接复用了 `data/public-after-sales-v2/sources/` 中已下载且有来源/许可清单的公开原文件，未制作新的业务政策正文。新增的是通用入库回执和原文件快照：

| 文件 | 通用文档 ID | 状态与分块 |
| --- | --- | --- |
| 消费者权益保护法实施条例，15 页 PDF | `ing-9fa7801550599a667a4c64039a0a92e60e2a9c3797918025` | 草稿，BGE-M3 语义分块 75 条 |
| 同条例的中国政府网 HTML | `ing-a372ea39d7ba692b814afff9661218c3bf980fd31b63c6a5` | 94 条结构切片；用于权限验收，发布为 customer-a 私有副本，正文仍为原公开来源字节 |

快照位置：

- PDF：`data/knowledge-imports/blobs/9b396d55cf76922d8d7067eaa18d710311c8b9b17177470c30fcc5d5b2887dc8/source.pdf`
- HTML：`data/knowledge-imports/blobs/b28535185ae9d3fbd004963a29dd79ae44d5c8e0be59fd0ac95983aa53440837/source.html`
- 实际导入清单：`.local/ingestion/acceptance/manifest.json`。
- 详细查看：运行上述 `list` / `show`；PDF 可本地打开，HTML 可用文本编辑器查看。接口只对允许读取的已发布文档提供原文件，并将 HTML 作为纯文本附件返回。

原有公开 PDF 已有在线文档，因此再次尝试将通用 PDF 副本发布到同一 public 范围时，返回 `ARTIFACT_ALREADY_PUBLISHED`。当前在线检索仍使用原有 453 个向量片段，不会因这次验收出现重复公开文档或自动换索引。

## 6. 升级与验证证据

- 数据库升级：`0008_conversation_persistence` → `0009_knowledge_ingestion`。
- 升级前备份：`.local/backups/pre-step-eleven-20261114T091710Z/database.dump`；SHA-256 为 `3c5f8e365d7dd887817ad391add192117477852312ad45d70f34e778df2b3b5d`。备份目录校验、既有行指纹和图检查点指纹均通过。
- 全量后端回归：162 项，149 项通过、13 项需独立 PostgreSQL 环境的会话专项按预期跳过，无失败。
- 入库专项：17 项 SQLite 通过；同 17 项在受限角色、临时 schema 的真实 PostgreSQL 中通过。正式库指纹不变，临时资源已清理。
- 迁移验收：空库到最新版本、旧种子库升级、核心约束与原记录保留均通过。
- 实际原文导入：PDF/HTML 共 169 个切片，重复导入不新增；PDF 实际调用本地 BGE-M3 做语义分块，没有调用付费聊天模型。
- 实际 HTTP：原文件哈希一致；HTML 以 `text/plain` 与 `sandbox` 返回；草稿不可下载；私有文件仅所属用户可读，另一用户和管理员均不可越权读取。
- 启动和再次重启后重复导入、旧聊天历史、既有业务表和在线向量索引保持一致，不重复插入 FAQ。

验证命令：

```powershell
.\.venv\Scripts\python.exe scripts/check_backend.py
.\.venv\Scripts\python.exe scripts/verify_ingestion.py
.\.venv\Scripts\python.exe scripts/verify_core_schema.py
```

本地报告在 `.local/ingestion/`：`live-upgrade.json`、`postgresql-verification.json`、`first-import.json`、`repeat-import.json`、`legacy-publish-rejected.json`、`private-publication.json`、`inspection.json`、`prepare-verification.json`、`http-verification.json`、`restart-verification.json`。这些报告和原文件快照不提交 Git。

## 7. 明确的边界

单文件限制 25 MiB，PDF 最多 200 页，提取正文最多 200 万字符，最多一万条切片。Markdown/TXT 当前要求 UTF-8，可带 BOM。扫描件、混合 PDF 中无文字的图片页需要先完成 OCR；系统明确拒绝遗漏这些页面，不生成替代正文。复杂版面与扫描识别仍需专门处理。

本步骤未实现 OCR、Web 爬虫、在线上传审核 UI、自动索引激活、跨版本有效性裁决或向量检索质量提升。不同内容的新版本保留独立记录，历史版本不会被静默覆盖。发布不等同于已进入当前向量索引，后续按第十二步继续接入。

解析边界参考：[pypdf 文本提取说明](https://pypdf.readthedocs.io/en/stable/user/extract-text.html)；Unicode 规范化参考：[Python unicodedata](https://docs.python.org/3/library/unicodedata.html)。项目行为以锁定版本和上述本地验证为准。
