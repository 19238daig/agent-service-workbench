# 第十二步：真实 Embedding、版本化索引与精确 pgvector 检索

本步将第十一步的通用文档切片接入真实向量索引，提供独立检索接口，并接回既有知识 Agent。当前只做精确余弦检索基线，不新增 BM25、RRF 或 ANN，也不把检索结果直接当作生成答案。

## 1. 本机结果

- 数据库升级为 `0010_dense_retrieval`，新增索引文档清单表和可选失效日期。
- 当前启用索引：`dense-v1-65ba87aeb7f78af757f93232b5824275a24745fd`。
- 11 份已发布原生文档、547 个真实 1024 维向量：原公开语料 453 块，加上第十一步 customer-a 私有 HTML 的 94 块。草稿 PDF 的 75 块未进入索引。
- 当前模型身份：`smart-cs-bge-m3@d9d80197728f4057df562b5248caa7bbe3a93a6cebd2bce7719ccbf5f2ad61b1`。这是本地 Ollama 返回的模型 manifest 身份，未把模型别名当成权重身份。
- 旧的 4 个索引及 1,416 个历史向量保留。所有新索引向量重新计算，没有复制历史随机/演示向量。
- 既有业务事实、文档正文、原文件、切片定位和入库回执保持不变。切换时只更新索引活动指针及已覆盖切片的向量状态。
- 实际账号验证及服务重启验证通过；用户 B、客服、管理员均不能检索 customer-a 的私有副本。
- 一次真实问答跑通意图路由、知识检索、合规审查、汇总，记录 1 次本地 Embedding、1 次本地 Reranker、3 次网关聊天模型调用，返回 2 条可访问来源。没有办理工单或执行资金操作。

## 2. 组件和处理链

| 组件 | 职责 |
| --- | --- |
| `retrieval/embedding.py` | 统一文档/查询 Embedding 合同，校验模型身份、1024 维、有限数值、非零向量及 L2 归一化 |
| `retrieval/indexes.py` | 从数据库规范切片构建待切换索引，校验来源、完整成员清单及原子切换 |
| `retrieval/policy.py` | 当前主体可见、已开始生效的来源/权限家族版本选择 |
| `retrieval/dense.py` | pgvector 精确排序、SQL 预过滤、查询与证据复核 |
| `memory/bge_memory.py` | 将新检索服务接入现有知识 Agent 和本地重排环节 |
| `schemas/retrieval.py` | 严格查询契约与证据响应 |
| `rag_cli.py` | 建索引、查看、切换及公开范围的命令行检索 |

```mermaid
flowchart LR
    A[原文件与入库回执] --> B[数据库规范切片]
    B --> C[真实本地 BGE-M3 Embedding]
    C --> D[待切换索引与文档清单]
    D --> E[完整性/模型/资料复核]
    E --> F[事务切换活动指针]
    Q[已认证问题] --> P[访问权限与当前有效版本]
    P --> V[精确余弦排序与 top-k]
    F --> V
    V --> R[来源与索引身份复核]
    R --> O[独立证据接口]
    R --> G[已有重排与知识 Agent]
```

构建不再解析文件夹、插入 FAQ 或重写旧文档。它读取 `knowledge_documents`、`knowledge_ingestions` 和规范 `knowledge_chunks`，验证原文件 SHA-256、切片正文哈希和完整序号后，再向量化。合成演示、测试、评测/数据集来源不作为在线候选语料。

旧公开语料通过原文件哈希及原生文档标记确认来源，只借用旧索引成员确定规范切片集；不读取旧向量作为模型输出。不同模型、输入模板、归一化合同或语料清单产生不同索引 ID。

## 3. 构建、切换与故障保护

`retrieval_index_documents` 保存每份文档的切片集、数量、文档指纹、切片指纹及不可变清单。新索引先完整生成并作为 inactive 保存，默认不影响线上指针。

写入采用逐行返回主键回执，并在提交前核对全部成员、向量数量、文档数量、维度与单位范数。模型或资料在构建期间变化时整次拒绝，不提交部分可用索引。激活再次检查当前资料、模型和完整清单，通过共享发布锁及活动索引 ID 比较后，在一个事务中切换指针。

本次真实批量首次尝试发生数量不一致，校验阻止了切换。失败的 inactive 尝试另行备份后，仅清理该新建失败索引，原索引和向量未动；随后加入逐行回执及提交前校验，并补充多切片回归，547 个向量全部通过核对后才切换。记录见 `.local/retrieval/rejected-stage.json` 和 `rejected-stage-backup.json`。不把这次失败隐藏为一次成功构建。

查询向量在请求前后核对实际模型身份；不兼容时拒绝查询，不自动回退到旧模型或随机向量。向量列目前固定 1024 维；不同维度需要新增迁移/表，不会裁剪或填零。构建无需调用聊天模型；仅 Embedding 本身不要求 Reranker 在线。

检索显式关闭查询事务内的 index scan、index-only scan、bitmap scan，使用精确余弦排序。当前没有建立 HNSW/IVFFlat 查询索引，不把近似检索结果称为精确基线。

## 4. 权限和有效版本规则

1. 认证主体来自服务端 Bearer 会话。请求不能指定 `user_id`、`role`、历史/未来查询日期或任意索引 ID。
2. public/support/admin/private 使用既有授权规则；管理员没有全局读取他人 private 文档的特权。
3. 通用文档在相同 `source_key + access_scope + owner_id` 家族内选择版本；版本名是不透明标识，不按 `v2/v10` 字符串排序。
4. 先选已开始生效的最新版本：按 `effective_from`，同日按入库回执时间排序，最后使用文档 ID 作稳定排序。
5. 再判断最新版本是否已过期或撤回。最新版本过期/撤回后，不自动恢复旧版本；已发布的新版本尚未入索引时，也不会转用本家族旧向量。
6. 生效期为 `[effective_from, effective_until)`，失效日当天不进入上下文。`effective_until` 可不填写；旧文档保留 NULL，没有补造失效日期。业务日期按 `Asia/Shanghai` 计算。
7. 权限与版本条件在 SQL `ORDER BY / LIMIT` 前生效。通过过滤后，再验证返回文档/切片指纹；变化时要求重建，禁止把旧草稿、旧文本当作新事实。
8. 进入和离开重排环节时复核证据，避免继续使用已撤回授权或已切换索引的候选。恢复运行的知识上下文指纹也包含业务日期与生效期。

旧公开文档保持已有独立文档身份，不自动推断 PDF/HTML 的跨载体新旧法律关系。检索的“当前有效”指符合上述元数据规则，不等于已经联网核验最新法规；跨文件冲突和回答边界仍按第十三步完善。历史原文件的有权限下载与当前检索资格分开处理，便于追溯旧引用。

`ready` 只表示向量已覆盖当前索引，不代表任何用户、任何日期都可以检索该文档。

## 5. 已有安装的操作

在根目录执行，继续使用 `.venv` 和 `.env`，无新增依赖或密钥：

```powershell
.\.venv\Scripts\python.exe -m smart_cs.rag_cli start-models
.\.venv\Scripts\python.exe -m smart_cs.rag_cli indexes

# 从已发布数据库切片构建，默认只暂存：
.\.venv\Scripts\python.exe -m smart_cs.rag_cli --report .local/retrieval/manual-stage.json index

# 核对报告后显式切换，两个 ID 取自上一步报告：
.\.venv\Scripts\python.exe -m smart_cs.rag_cli activate --index-id <new_id> --expected-active <current_id>

# 或明确要求构建完成后立即切换：
.\.venv\Scripts\python.exe -m smart_cs.rag_cli index --activate

.\.venv\Scripts\python.exe -m smart_cs.rag_cli status
.\.venv\Scripts\python.exe -m smart_cs.rag_cli search --query "订阅到期后自动扣款，之前是否需要告知消费者？" --top-k 5
```

CLI `search` 默认只有 public 范围，不提供随意冒充用户的参数；私有检索请使用真实登录 API。重复构建同一模型合同和同一资料清单时复用完整索引，不重新计算向量。

回切另一受校验索引，需要先恢复其对应模型，且当前资料清单仍兼容，再使用 `activate` 的比较切换。旧 `bge-v1-*` 协议不能直接成为新检索服务的活动索引；本次升级的整体回退需配套旧代码和数据库备份，不能单独修改 active 标志。

## 6. 全新空知识库的首次准备

已有在线资料的本机跳过本节，直接按上一节重建。新库先完成根目录数据库/账号准备，再下载真实公开资料并生成原生文件导入清单：

```powershell
.\.venv\Scripts\python.exe scripts/prepare_public_v2.py
.\.venv\Scripts\python.exe -m smart_cs.rag_cli start-models
.\.venv\Scripts\python.exe scripts/prepare_public_ingestion.py
.\.venv\Scripts\python.exe -m smart_cs.ingestion.cli batch .local/public-ingestion-v2/manifest.json --publish
.\.venv\Scripts\python.exe -m smart_cs.rag_cli index --activate
.\.venv\Scripts\python.exe start.py --open-browser
```

准备脚本只复制并核对已下载的原始 PDF/HTML，JSON 仅描述来源、许可、权限、版本和分块配置；不会生成替代政策正文。目录和许可继续见 `data/public-after-sales-v2/`。新库通用文档 ID 可不同于旧公开索引，评测允许用一致的原文件 SHA-256 确认同一证据载体，仍必须匹配页码和证据短语，不能只凭同名文件计命中。

## 7. 检索 API

`POST /api/knowledge/search`，需登录 Bearer；响应 `Cache-Control: no-store`。

```json
{
  "query": "会员自动续费前，商家需要告知我吗？",
  "top_k": 5,
  "collections": ["consumer_reference", "helpdesk_reference"]
}
```

返回活动索引 ID、实际模型身份、业务日期及证据列表。证据包含文档/块 ID、原文件哈希、版本、生效期、页码/标题/定位、来源 URL 和余弦相似度，不返回原始向量或全部内部索引清单。

`top_k` 为 1–50，问题为 1–2000 字符；集合限定在既定业务范围。余弦分数不是答案正确概率。纯向量最近邻总会找相近候选，不承担拒答决策；`evidence_only=true` 明确表示不是生成答案。原 `/api/chat` 与流式聊天继续经过现有知识 Agent、重排和合规审查。

## 8. 真实检索诊断与已知失败

报告：`.local/retrieval/dense-development-evaluation.json`。使用冻结 `agent-eval-v1` 的 **train 开发候选**，没有修改问题/标签、把标签导入知识库或据本次结果调整查询/阈值。没有调用 Reranker 或聊天模型。

| 指标 | 本次结果 |
| --- | --- |
| 开发候选总数 | 35 |
| 可回答的检索候选 | 24 |
| top-5 命中证据的候选 | 18 |
| 平均证据 Recall@5 | 0.75 |
| 平均证据 Recall@20 | 0.7917 |
| MRR@5 | 0.5833 |
| 执行错误 | 0 |
| 独立人工金标 | 0 |

6 个未完整命中的样例是 `rag-new-open`、`rag-customer-priority`、`rag-unassigned`、`rag-macro-immediate`、`rag-macro-conflict`、`rag-find-and-macro`。逐例结果和失败保留在报告中；不可回答与仅生成场景不冒充向量拒答/回答评分。报告 `passed` 仅代表诊断执行完成，不表示所有质量指标达标。

这证明部分同义需求可以找到有原文定位的证据，同时也量出了当前稠密检索的不足。它不是人工金标准上的 75% 问答准确率。后续继续做引用、拒答、冲突处理和正式检索消融，不把小样本候选诊断包装成生产效果。

```powershell
.\.venv\Scripts\python.exe scripts/evaluate_dense.py --split train --output .local/retrieval/new-dense-diagnostic.json
```

报告不覆盖旧结果，需指定新的输出路径。

## 9. 工程验证与备份

- 全量回归执行 186 项：167 通过，19 项需要实际 PostgreSQL/pgvector 的测试按预期跳过，无失败。
- 后续批量存储补丁的 PostgreSQL 专项 24 项实际通过，包括多切片提交、故障、模型切换、权限、版本、失效/撤回及数据漂移；SQL 排序测试的向量是明确标注的测试桩，不计作模型效果。
- 认证与直接 API 专项在 PostgreSQL 中 15 项通过；补充入库 17 项、评测资产 9 项针对性回归通过。
- 空库/旧种子库到最新迁移、既有记录保留、模型/维度校验、原文件和切片哈希、实际账号及两次启动验证通过。
- 模型兼容与数据库结构检查通过，旧 4 个索引和 1,416 个向量核对保留。第三方 CI 配置已补入专项命令，未声称已在远程 Actions 执行。

升级前备份：`.local/backups/pre-step-twelve-20261114T101929Z/database.dump`；SHA-256：`f6dc829b3e4845d6b6f5a03bdb959440a5f21c18755593ce737d058cdd303f5d`。迁移前后既有行和检查点指纹一致。

报告在 `.local/retrieval/`：`live-upgrade.json`、`staged-index.json`、`activation.json`、`activate-verification.json`、`postgresql-verification.json`、`http-verification.json`、`restart-verification.json`、`live-chat-verification.json`。重复入库状态见 `.local/ingestion/after-dense-index.json`。所有本地报告、备份和原始私有快照均不提交 Git。

```powershell
.\.venv\Scripts\python.exe scripts/check_backend.py
.\.venv\Scripts\python.exe scripts/verify_dense_retrieval.py
.\.venv\Scripts\python.exe scripts/verify_core_schema.py
.\.venv\Scripts\python.exe -m alembic check
.\.venv\Scripts\python.exe -m pip check
```

官方依据：[pgvector 的精确/近似查询说明](https://github.com/pgvector/pgvector)、[Ollama Embedding API](https://docs.ollama.com/api/embed)。本项目关闭输入静默截断，实际维度和非零向量由返回值验证，具体行为以上述本地报告为准。
