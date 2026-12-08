# 第六步：核心数据库模型、约束与迁移

实施日期：2026-11-14。对应路线图第 06 步。

已新增会话/消息模型、增量迁移、会话仓储及可复现种子，并加强现有金额、归属、状态、消息位置和调用关联约束。真实 PostgreSQL 的空库升级、旧种子库升级、预检阻止不合格数据、事务回滚及并发消息编号均通过验收。

**本步准备会话持久化结构和仓储，不改变当前聊天历史的运行来源。** 在线聊天仍使用原有 Redis/进程内存与 MemorySaver；API 历史接入 PostgreSQL、可信主体绑定和 PostgreSQL Checkpointer 按第 07/10 步实施，不能据新增表宣称完整会话恢复已完成。

## 1. 当前模型与迁移

迁移链为：

`0001_foundation → 0002_local_bge → 0003_run_observability → 0004_core_sessions`

历史迁移文件未改写；新需求通过 `migrations/versions/0004_core_sessions.py` 增量表达，迁移不导入当前 ORM 作为历史定义。现有 ORM 与数据库结构经 `alembic check` 验证一致。

当前共 14 张应用表，另有 Alembic 自身的版本表：

| 类型 | 表 |
| --- | --- |
| 用户/订单/工单 | `users`、`orders`、`tickets`、`ticket_events` |
| 会话/消息 | `chat_sessions`、`chat_messages` |
| 知识/索引 | `knowledge_documents`、`knowledge_chunks`、`retrieval_indexes`、`knowledge_embeddings` |
| 评测资产 | `dataset_releases`、`dataset_samples` |
| 运行观测 | `execution_runs`、`model_call_records` |

```mermaid
erDiagram
    users ||--o{ orders : owns
    users ||--o{ tickets : owns
    orders o|--o{ tickets : optional_order
    tickets ||--o{ ticket_events : records
    users ||--o{ chat_sessions : owns
    chat_sessions ||--o{ chat_messages : contains
    knowledge_documents ||--o{ knowledge_chunks : contains
    retrieval_indexes ||--o{ knowledge_embeddings : versions
    knowledge_chunks ||--o{ knowledge_embeddings : embeds
    dataset_releases ||--o{ dataset_samples : contains
    execution_runs ||--o{ model_call_records : records
```

`execution_runs.session_id` 目前仍是历史运行标签，未直接加上新会话外键；否则既有运行和当前聊天会因尚未建立会话行而失效。没有伪造历史会话或把未经确认的客户端身份批量补成可信用户。正式绑定和历史迁移在第十步接入时完成。

## 2. 新会话模型

`ChatSession` 包含会话 ID、用户外键、标题、active/archived 状态、应用图版本标签、下一消息序号、版本号、来源与 UTC 时间。`graph_version` 是版本预留字段，不等于图检查点。

`ChatMessage` 包含消息 ID、会话/用户、正整数序号、user/assistant 角色、正文、来源与 UTC 时间。它通过 `(session_id,user_id)` 复合外键关联会话，避免把消息插入另一个归属的会话；`(session_id,sequence)` 唯一，按会话稳定排序。内部 system/tool 消息不属于这张产品消息表的当前角色集合。

`repositories/conversations.py` 提供 create/append/history 基础仓储。追加消息时在同一事务内执行原子 UPDATE 分配序号并插入消息；插入失败会一起回滚计数器。PostgreSQL 实测 8 个并发追加请求得到连续且唯一的 1–8 序号，主键冲突后下一条编号正确。查询按工作区过滤，但客户端声明的工作区不是登录认证，本步没有完成身份鉴权。

会话删除时消息按声明的外键级联删除；目前未对外开放删除接口。未来产品删除、归档、保留与审计规则仍应由服务层决定，不能把数据库级联当作用户权限。

## 3. 约束与索引

| 对象 | 本步约束或行为 |
| --- | --- |
| 金额 | 订单使用 `NUMERIC(12,2)` 与 Python `Decimal`，非负且不超过 `9999999999.99`；真实 PostgreSQL 测试拒绝 NaN、负值及溢出 |
| 币种 | 当前业务契约只允许 CNY；不是已实现多币种 |
| 订单状态 | pending_shipment/shipped/delivered/cancelled，新增其他业务状态须走后续迁移 |
| 订单归属 | `orders(id,user_id)` 唯一；工单通过复合外键保证关联订单属于同一用户，空订单关联仍允许 |
| 工单 | 类型集合明确，版本号至少 1；原优先级、状态和用户外键继续生效 |
| 工单事件 | 起止状态枚举有效；状态转换顺序与事件原子性继续由仓储事务控制，不用 CHECK 冒充完整状态机 |
| 知识片段 | ordinal 非负、页码为正或空、token 数非负或空；旧 `chunk_set IS NULL` 的片段位置也有唯一部分索引，堵住 NULL 对普通唯一约束的空隙 |
| 调用关联 | 模型调用的 run/request/trace 三元组必须匹配同一运行；合法状态、调用种类及有限非负耗时受数据库约束 |
| 运行完成 | running 没有完成时间，终态必须有完成时间；保留既有运行事实 |
| 查询索引 | 用户订单时间、用户会话更新时间、用户消息时间及会话消息位置等索引支持后续列表查询 |

`Decimal('99.10')` 往返测试保持两位定点值。数据库列的 scale 会规范存储精度，面向用户输入的超精度拒绝、订单可退额度和退款政策计算应在第八步业务服务实现，不能只靠数据库自动舍入。当前不执行真实资金退款。

保留旧测试适配器的 claim/account_open/account_change 类型以兼容既有数据，不表示当前接通了对应金融业务。数据库归属一致性也不能替代第七步的可信身份与角色权限。

## 4. 种子与数据查看

原 20 个合成用户、200 个订单、500 张工单与 670 条合成标注保持原定义。新增 20 个合成会话和 40 条合成历史消息，ID 使用 `fixture-session-*`、`fixture-message-*`，来源为 `synthetic_fixture`，不包含真实客户记录，不用于线上知识检索。

重复初始化不会重置已有订单/工单状态，也不会重置已存在会话的消息编号、补回被编辑的消息或覆盖追加历史。旧 94 条评测候选仍保留，数据样本总量是 764。本机有此前验证产生的额外用户/工单，因此实际业务表计数可能高于种子规模。

现有入口继续适用：

```powershell
cd E:\smart-cs-multi-agent
.\.venv\Scripts\python.exe -m smart_cs.foundation prepare --start-services
.\.venv\Scripts\python.exe -m smart_cs.foundation status
.\.venv\Scripts\python.exe -m alembic current
.\.venv\Scripts\python.exe -m alembic check
```

也可以打开 `http://127.0.0.1:8000/api/foundation` 查看新表计数和 `missing_tables`。统计会列出缺失的表，不把未建的表伪报为 0 行；SQLite 仍仅是明确的测试适配器。

## 5. 升级与备份

新迁移先预检已有金额、枚举、关联和唯一位置；有不符合新契约的数据时停止，不静默改值、删行或重写身份。生产迁移路径以本项目 PostgreSQL 为验收对象，SQLite 用于 ORM 建表与仓储测试。

本轮在正式升级前短暂停止了本项目 API，使用 pg_dump custom 格式备份，并以字节方式写文件，避免 PowerShell 文本重定向损坏二进制归档。

- 备份：`.local/backups/pre-step-six-20261114T050718Z/database.dump`
- SHA-256：`801801afdac768359363e6c802d320f5f3448ce0a62394d2b3c6e6083299f765`
- 备份清单：同目录 `manifest.json`，含迁移前各应用表的行数与内容摘要。
- 正式升级记录：`.local/database/live-upgrade.json`。

实际从 `0003_run_observability` 升至 `0004_core_sessions`；前后既有表的行数和行内容摘要均一致。随后新增会话种子，二次执行种子无变化，旧业务表、知识版本、数据集和运行记录仍保持原值。API 已恢复，旧调用记录仍可读取，当前 RAG 活动索引仍为 453 个片段。

`scripts/apply_core_schema.py` 是本机维护脚本，会备份当前配置的项目数据库再升级、播种和核对既有行，建议在停止本项目写入后运行，不当作在线迁移协调器。它不会自动恢复旧备份。若要恢复，应先恢复到独立空库验证，再按明确维护流程切换，不覆盖当前运行中的业务库。

本迁移在会话有数据时拒绝直接 downgrade 删除消息；原始备份与新数据都必须先保留。

## 6. 可复现验收

```powershell
.\.venv\Scripts\python.exe scripts/verify_core_schema.py
.\.venv\Scripts\python.exe scripts/verify_database_foundation.py
.\.venv\Scripts\python.exe scripts/check_backend.py
```

`verify_core_schema.py` 只在随机命名的 `foundation_verify_*` 隔离 schema 中验证，结束后只清理自己创建的 schema，不清空本机业务库。覆盖：

- 空 schema 从零升级到 head，14 张应用表齐全。
- 在 0003 上建立旧种子并修改工单状态，再升级到 head；旧行保持一致。
- 故意插入旧版本允许的 USD 测试记录，新迁移拒绝升级，原值和版本仍保留；只在隔离测试里移除该自建坏样例后继续验证。
- 金额、NaN/溢出、主外键、跨归属订单/消息、枚举、重复消息位置、旧空批次片段唯一性、run/trace 关联、并发消息序号和事务回滚。
- 重复种子保留追加历史与已修改状态。

25 项真实 PostgreSQL 检查通过，89 项后端回归通过；空库迁移、已有种子库升级、Alembic 一致性及应用重启后的 HTTP 检查通过。CI 已新增 `verify_core_schema.py`，远端 CI 尚未触发。

证据文件：`.local/database/core-schema-verification.json`、`live-upgrade.json`、`http-verification.json`、`phase-six-acceptance.json`，以及 `.local/checks/backend.json`。数据库备份保留本机，不加入源码版本库。
