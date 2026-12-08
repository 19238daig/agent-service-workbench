# 第十步：持久化会话与 PostgreSQL 图检查点

本步骤把在线聊天接入 PostgreSQL 产品历史，并为 LangGraph 接入官方异步 PostgreSQL Checkpointer。适用范围是当前本地演示的只读 Agent 流程；审批和受控 Agent 写入仍在后续步骤实现。

## 1. 已实现的行为

- 用户消息、最终答复、会话、处理轮次和运行记录持久化。重启后仍能查看、继续本人会话，不依赖 Redis 或浏览器缓存恢复正文。
- 服务端生成 `session_id` 和独立的 `thread_id`，以会话归属关联图状态；客户端只提交有权限的会话 ID。
- 中断后显式点击“恢复上轮处理”。恢复复用原提问和轮次，创建新的运行记录，保留上次失败或中断的运行。
- 已完成节点通过检查点恢复；如果图已完成、最终答复尚未写入聊天表，则直接补存经过审查的答复，避免再执行模型。
- 同一会话只允许一个执行请求，正在执行时再次请求返回 `409 SESSION_BUSY`。未完成轮次不能插入新问题，需先恢复或新建会话。
- 历史页面只返回用户消息、最终答复和公开的节点摘要、引用；不返回图原始状态、草稿、检查点 ID 或模型提示词。

## 2. 存储结构与职责

| 存储 | 作用 |
| --- | --- |
| `public.chat_sessions` | 归属、标题、图版本、服务端线程 ID、活动运行和消息序号 |
| `public.chat_messages` | 有序产品消息；用户输入及经过审查的最终答复 |
| `public.chat_turns` | 同一提问的处理状态、尝试次数、输入/输出消息和当前运行绑定 |
| `public.execution_runs` / `model_call_records` | 每次尝试的真实节点、调用、错误码和 usage；恢复运行保留 `resumed_from_run_id` |
| `smart_cs_checkpoints` schema | 官方 Checkpointer 的四张内部表，保存私有图状态和待执行节点 |
| Redis | 保留缓存适配能力；在线产品历史读取和恢复均不以 Redis 为事实来源 |
| 浏览器 | 当前账号的草稿和显示缓存；清空后仍可从服务器同步已提交消息 |

Checkpointer 内部表为 `checkpoint_migrations`、`checkpoints`、`checkpoint_blobs`、`checkpoint_writes`。不向普通 API 暴露这些表的内容。产品表通过复合外键约束会话、主体、运行和消息归属；最终答复、轮次完成、运行完成在同一数据库事务中提交。

```mermaid
flowchart TD
    A[认证身份与请求] --> B[校验本人会话及图版本]
    B --> C[按服务端 thread_id 获取 PostgreSQL advisory lock]
    C --> D[事务保存提问 / 轮次 / run 绑定]
    D --> E[四 Agent 工作流与确定性 Supervisor]
    E <--> P[私有 PostgreSQL Checkpointer]
    E --> F[经过合规审查的最终答复]
    F --> G[事务保存答复并完成轮次和 run]
    G --> H[历史 API 与 React 会话列表]
    R[显式恢复请求] --> B
```

## 3. 恢复约束与崩溃窗口

当前图版本为 `smart-cs-readonly-v2`。恢复前校验本人归属、会话状态、图版本、Agent 只读能力、当前角色、模型配置指纹和可见资料/业务事实指纹。文档权限、内容版本、活动索引、工单版本/分派或订单事实版本变化时，要求新建会话，不沿用旧的草稿上下文。

每个节点使用本次请求可信的主体、轮次和 run/trace 绑定，覆盖检查点中的旧身份上下文。模型配置指纹涵盖别名、接口、温度、输出上限和超时，不保存或展示密钥。

| 中断时点 | 再次显式恢复时的行为 |
| --- | --- |
| 提问已入库，尚无本轮输入检查点 | 使用原提问启动同一轮次，不新增用户消息 |
| 已保存部分节点结果 | 从待执行节点继续；已成功保存的节点不重复执行 |
| 图已完成，答复事务尚未提交 | 读取本轮完成检查点，补存最终答复，不调用模型 |
| 答复事务已提交但客户端未收到 | 历史已有唯一答复；恢复返回 `TURN_ALREADY_COMPLETED`，刷新历史即可 |
| 本轮未启动，线程还停在上一轮完成状态 | 比较 `turn_id`，不会把上一轮答案发布为新问题的答复 |

执行锁和图写入使用同一条 Psycopg 连接。断开的旧执行连接不能悄悄换连接后覆盖新运行的检查点。所有图执行使用 `durability='sync'`。序列化关闭 pickle，并启用受限类型反序列化；节点异常先转换为安全错误码，再进入检查点错误记录。

外部模型已返回但节点检查点尚未保存时崩溃，该节点仍可能重新调用并产生费用。这不是模型调用的“恰好一次”保证。当前恢复仅开放只读 Agent 流程；未来写操作仍必须补齐审批、幂等和执行记录。

## 4. API 与页面

| 接口 | 行为 |
| --- | --- |
| `POST /api/chat` | 创建/继续本人会话，返回最终答复 |
| `POST /api/chat/stream` | 相同的持久化流程，输出真实节点 SSE 事件 |
| `GET /api/sessions?limit=50&offset=0` | 本人服务器会话分页，支持用户、客服、管理员各自私有列表 |
| `GET /api/sessions/{id}` | 安全状态和 `can_continue` / `can_resume`，不返回图状态 |
| `GET /api/history/{id}?limit=100&before=N` | 从 PostgreSQL 读取消息；按消息序号向前分页，单次最多 200 条 |
| `POST /api/sessions/{id}/resume`，JSON `{}` | 显式恢复上轮，返回 SSE；拒绝任意 `thread_id`、`checkpoint_id`、`state`、`user_id` |
| `GET /api/runs/{id}` | 查询本人的运行和调用记录，包含轮次、图版本与恢复关联 |

打开 [本地工作台](http://127.0.0.1:8000/) 登录原有账号即可。左侧增加“刷新历史”“更多会话”，消息上方支持“加载更早消息”；中断轮次显示“恢复上轮处理”和“新建对话”。查看历史、刷新页面和清空浏览器缓存均不会自动触发模型。

退出登录后清除该账号浏览器历史缓存，并拒绝迟到异步响应重新写入缓存。删除对话按钮仅移除本浏览器缓存，服务器历史可通过“刷新历史”重新取回；本步骤没有实现数据删除接口。

## 5. 旧数据与升级

- 核心迁移：`0007_ticket_service` → `0008_conversation_persistence`。
- 既有会话保留原来的图版本，`thread_id` 为 NULL。既有消息、订单、工单、运行和审计记录全部保留，未推断或伪造历史图检查点。
- 第六步的 20 个合成会话和 40 条合成消息保持原样；它们不是实际用户模型对话。
- 旧版 Redis/内存历史没有自动导入 PostgreSQL。若服务器没有旧正文，浏览器已有的旧记录继续保留并明确标为本地旧记录；继续发送时新建服务器会话。
- 本次升级前的备份：`.local/backups/pre-step-ten-20261114T083256Z/database.dump`，SHA-256：`5635d9e8329141d0a950cdb981a4aeba29e5470574d923996e00c1f878a69e00`；已检查备份目录并核对升级前后既有行指纹一致。

`scripts/apply_conversation_schema.py` 是本次一次性维护脚本，重复执行会拒绝旧版本前提不符的迁移。日常启动继续使用根目录启动脚本；启动器执行幂等的 Alembic/数据准备和官方检查点建表。API 生命周期只检查并打开存储，不静默回退到内存。

## 6. 环境与复现

继续使用根目录 `.env` 和 `.venv`，不需要新增密钥。锁定依赖新增 `langgraph-checkpoint-postgres==3.2.1`、`psycopg-pool==3.3.3`，与现有 LangGraph 1.2.21 / Checkpoint 4.3.1 / Psycopg 3.3.9 配套，`pip check` 通过。

Windows 启动器显式使用 Selector 事件循环，满足 Psycopg 异步连接要求。直接使用 Uvicorn 时也需要指定兼容工厂：

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements.lock.txt
.\.venv\Scripts\python.exe -m smart_cs.foundation prepare --start-services
.\.venv\Scripts\python.exe start.py --open-browser
# 直接启动 API 时：
.\.venv\Scripts\python.exe -m uvicorn smart_cs.api.main:app --host 127.0.0.1 --port 8000 --loop smart_cs.persistence.loop:loop_factory
```

验证命令在项目根目录执行：

```powershell
.\.venv\Scripts\python.exe scripts/check_backend.py
.\.venv\Scripts\python.exe scripts/verify_core_schema.py
.\.venv\Scripts\python.exe scripts/verify_auth.py
.\.venv\Scripts\python.exe scripts/verify_conversations.py
cd frontend
npm run build
npm run test:e2e
```

PostgreSQL 专项脚本使用限制权限的临时角色和独立 schema，清理后比较正式库指纹，不能写入正式业务表。普通后端回归跳过这些需要实际 PostgreSQL 的专项测试；真实验证另行执行，不将跳过算作已执行通过。

## 7. 本次验收证据

- 后端回归：144 项，132 项通过、12 项 PostgreSQL 专项跳过；新增的第 13 个检查点场景在独立 PostgreSQL 专项实际执行。无失败。
- PostgreSQL 会话专项：13 项实际通过，涵盖新连接池恢复、发布崩溃窗口、消息去重、并发、越权、授权/模型/版本变化及严格序列化。
- PostgreSQL 认证与直接 API 归属专项：14 项实际通过，包含产品历史和严格恢复接口用例；正式库指纹不变，临时角色/schema 已清理。
- 空库与旧种子库升级、核心约束和原数据保留验证通过。
- 页面完整回归 17 项通过；补充旧版浏览器缓存保护后，认证/会话页面 7 项针对性回归通过，构建通过。
- 真实 API + 真实模型验收：保存一个带明确“第十步中断恢复验收”标签的未执行轮次，重启 API 后显式恢复，调用 3 次模型，执行 5 个真实节点；历史仅一问一答。再次重启后原消息 ID/内容/顺序不变，追问“刚才那张工单”仍使用相同线程并正确查到工单。未创建或改变任何订单、工单、工单事件。
- 实际 Edge 页面在桌面和 390px 移动尺寸验收；清空浏览器历史缓存后重新登录/刷新，仍可取回服务器会话，查看过程未触发模型。

报告在 `.local/conversations/`：`live-upgrade.json`、`postgresql-verification.json`、`prepare.json`、`recover.json`、`verify-restart.json`、`live-browser-pending.json`、`live-browser-restored.json`。截图为 `pending-1440.png` / `pending-390.png` / `restored-1440.png` / `restored-390.png`。这些本地验收产物不提交到 Git。

## 8. 后续步骤仍需完成

当前没有后台任务执行器、可续读 SSE 事件日志、审批中断恢复或 Agent 直接写入授权。浏览器断开可能取消本次请求；再次打开页面读取状态后显式恢复。没有把聊天内容自动向量化为共享长期记忆，也未实现长期记忆管理。这些能力不能仅凭“接入 Checkpointer”宣称完成。

官方依据：[LangGraph Persistence](https://docs.langchain.com/oss/python/langgraph/persistence)、[Checkpointer 参考](https://reference.langchain.com/python/langgraph/checkpoints)。具体恢复行为以上述本地故障场景测试为准。
