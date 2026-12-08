# 第20步：持久化运行与 SSE 断线续读

聊天现在采用“提交请求 → 后台执行 → 订阅数据库事件”的流程。浏览器刷新、网络断开或切换会话，只会结束订阅，不会取消图执行。提交使用稳定的客户端请求标识，读取历史、查询状态和重新订阅均不会启动模型或业务写入。

四个业务 Agent、有限任务 Supervisor、RAG 引用、确认审批和工单幂等执行继续使用第13–18步的实现。本步没有新增业务 Agent，也没有替换第19步的文档 Worker。

## 架构和持久化

```mermaid
flowchart LR
    UI[React 聊天界面] -->|POST 一次 稳定请求ID| API[RunService]
    API -->|事务内核对请求键和配额| SQL[(PostgreSQL 请求 / 轮次 / 用户消息)]
    SQL --> EX[RunExecutor 后台监督器]
    EX -->|排队超时| END
    EX --> LOCK[会话执行锁与执行令牌]
    LOCK --> GRAPH[原四Agent图与受保护动作执行]
    GRAPH <--> CP[(原 PostgreSQL 图检查点)]
    GRAPH --> EV[(run_events 持久化公开事件)]
    GRAPH --> END[(终态事件 / 最终消息 / 运行状态 同事务)]
    UI -->|GET + Last-Event-ID| SUB[只读事件订阅]
    EV --> SUB
    END --> SUB
    SUB --> UI
```

新增迁移 `0014_durable_runs`：

| 数据表 | 保存内容 |
| --- | --- |
| `run_controls` | 运行、主体、会话、轮次、提交时认证会话、幂等键、请求哈希、状态、令牌、心跳、租期、事件计数 |
| `run_events` | 运行内连续递增的事件序号、事件类型、已投影的公开载荷及时间 |

`execution_runs` 增加允许 `queued/interrupted` 的状态约束，保留旧记录。用户消息、轮次、运行和排队命令在同一事务中登记；最终已审查答复、助手消息、轮次终态和终态事件在同一事务中提交。

执行器由 FastAPI lifespan 启动，属于应用后台监督器，不属于某个 HTTP 请求或 StreamingResponse。队列与事件保存在数据库，支持多个 API 进程通过原会话级 PostgreSQL 锁互斥领取。第19步的 Linux Celery Worker 继续处理文档解析、向量化和离线评测；聊天执行没有混入它的管理员任务队列，也没有给它额外的账号或工单数据库权限。

## API

新接口均要求真实登录，运行及事件按当前账号过滤；修改请求体不能切换主体。

| 方法与路径 | 行为 |
| --- | --- |
| `POST /api/runs` | 返回202及运行描述，不等待模型回答 |
| `GET /api/runs/{run_id}` | 原运行记录加持久化状态、最后事件序号及终态结果 |
| `GET /api/runs/by-request/{client_request_id}` | 按当前账号的请求键查回已提交运行，处理提交响应丢失 |
| `GET /api/runs/{run_id}/events` | 从游标之后重放事件，并等待该运行后续事件 |
| `POST /api/runs/{run_id}/cancel` | 取消排队运行或停止运行的后续处理 |
| `POST /api/runs/{run_id}/resume` | 显式恢复当前轮次，生成关联的新运行 |
| `POST /api/sessions/{session_id}/runs/resume` | 按会话显式恢复，供 React 调用 |

提交示例：

```json
{
  "client_request_id": "a-stable-client-request-uuid",
  "session_id": null,
  "message": "请只查询我的订单当前状态，不要创建或修改工单。"
}
```

同一账号的相同请求键与相同消息、会话、操作会返回原运行。使用同一键改变参数时返回 `409`。标识要求 16–100 个英文字母、数字、下划线、点、冒号或连字符。新消息或主动发起的另一轮恢复使用新键，网络重试沿用原键和原参数。

## 批次 4 统一受理与排队期限

正式登录请求通过 `RunService.submit` 在同一 PostgreSQL 事务内检查幂等键、活动配额并保存排队记录。重复请求优先返回原运行。新请求超出单账号或全局配额时分别返回 `RUN_USER_ACTIVE_LIMIT` 或 `RUN_QUEUE_FULL`，HTTP 状态为 `429`，`Retry-After` 为 3 秒。拒绝时不创建会话、消息或运行。默认每个账号最多 2 个活动运行，全局最多 8 个待执行运行。 [部署配置](../deployment.md#环境变量)

执行器即使满载，也会在每次轮询时清理到期的排队运行。过期的运行、对应轮次、会话占用和 `RUN_QUEUE_EXPIRED` 终态事件一并提交。已保存的用户问题可通过「重新排队」生成新的运行并复用原轮次。领取之后使用现有执行超时、取消和租约规则。批次 4 复用现有会话及运行表。

工作台显示提交、排队、执行和重连状态。收到 `429` 时保留问题，等待提示时间后可沿用原请求键重试。提交响应丢失时先按请求键查询。已有运行通过 `Last-Event-ID` 续读，刷新页面也会保留已读位置。

复验使用隔离 PostgreSQL、合成账号和固定模型输出。

```powershell
.\.venv\Scripts\python.exe scripts/verify_durable_runs.py
npm.cmd --prefix frontend run build
npm.cmd --prefix frontend run test:e2e -- e2e/durable.spec.ts
```

本地验收通过 PostgreSQL 持久化运行 23 项、旧会话 13 项，以及工作台 Playwright 44 项。两个独立进程争抢最后一个名额时只受理一笔，并发提交同一请求键时返回同一个运行编号。执行器满载时，排队过期会生成一条终态事件。网络断流及暂时返回 `503` 后，浏览器用同一游标续读，刷新也不会新增提交。另在 1440×900 和 390×844 下通过真实 API 验证登录、提问和历史恢复。 [持久化运行测试](../../tests/test_durable_runs.py) · [工作台重连测试](../../frontend/e2e/durable.spec.ts)

`GET /api/runs/{id}` 保留原 `status/model_calls/usage/nodes` 等字段，新增 `run_status/durability/last_event_id/can_subscribe/result_event`。取消请求尚未完成时，原运行记录仍为running，`run_status`显示`cancel_requested`。

原 `POST /api/chat`、`POST /api/chat/stream`、`POST /api/sessions/{id}/resume` 仍可用；真实认证请求也先登记持久化运行。老客户端未提供请求键时无法识别“回答已经结束后又重发的另一次POST”，因此 React 已改用新接口并保存请求键。显式离线测试适配器保留原内存调用方式。

## SSE 协议与 React 行为

SSE 使用 UTF-8、`text/event-stream`、`id/event/data`字段，事件间用空行分隔；续读使用 `Last-Event-ID`，这些字段语义对应 [WHATWG SSE 标准](https://html.spec.whatwg.org/multipage/server-sent-events.html#the-last-event-id-header)。本项目将ID限制为运行内非负整数游标，不接受其他运行的数据库主键或检查点ID。

```text
id: 12
event: node_end
data: {"type":"node_end","run_id":"...","node":"knowledge_rag","status":"done"}

```

请求头 `Last-Event-ID: 12` 或查询参数 `?after=12` 返回序号大于12的事件。两者同时提供必须一致；负数、无效值或超过当前运行末尾的游标会拒绝。事件按页读取，每页最多100条。空闲订阅每10秒发送注释心跳；收到终态后结束。如果游标已经指向最后一条终态事件，返回无新ID的`stream_end`，客户端可查询运行结果。

浏览器使用带Bearer令牌的`fetch`读取SSE，手动保存游标，不使用无法直接设置该认证头的原生EventSource构造方式。重连只发GET，按序号丢弃重复帧；UTF-8跨块、CRLF和多行data继续按增量解析。当前采用250毫秒数据库轮询，后续吞吐优化可改为通知唤醒，同时保留数据库续读语义。

React 已完成的交互：

1. 发送前在本账号工作区保存稳定请求键和原会话参数，提交得到run ID后开始订阅。
2. 断线时有限次重连原run，携带最后事件ID，不重发创建或恢复命令。
3. 刷新后读取服务器历史；发现后台run时恢复等待消息和实际节点轨迹，并通过GET重新订阅。
4. 提交响应丢失、浏览器尚未保存run ID时，用已保存请求键GET查回运行；找不到时显示明确提示，不在页面挂载时自动POST。
5. 点击正在处理或已经完成运行的“重试”，先查询并重新订阅原运行；只有用户主动恢复失败、中断或取消的处理时才提交恢复命令。
6. 订阅清理只关闭网络读取，切换账号仍使用原认证生命周期清理请求、工作区和凭据。

运行事件只保存 ChatService 投影后的session、节点摘要、模型调用元数据和已审核结果，不保存原始LangGraph事件、提示词、私有草稿或模型推理文本。跨账号读取、订阅、按请求键查询及取消均拒绝；订阅过程中也复核当前账号、角色和认证会话。

## 取消、进程中断与恢复

| 发生情况 | 行为 |
| --- | --- |
| 浏览器刷新、断网、关闭订阅 | 后台继续执行；只读重连原run |
| 排队时显式取消 | 原子记录取消终态；不调用模型 |
| 执行时显式取消 | 记录`cancel_requested`，停止后续节点及模型调用，提交前阻止该run继续写业务 |
| 取消时业务事务已经提交 | 保留工单、事件和执行回执，取消事件带真实`action_execution`；不声称回滚 |
| 排队期间服务进程重启 | 命令仍在数据库，执行器启动后领取 |
| 执行期间进程退出 | 心跳超时且会话锁可重新取得后，标记`interrupted`，不自动重放模型 |
| 用户显式恢复 | 校验主体、角色、模型、业务上下文、图版本、审批和检查点，关联同一turn并创建新run |
| 恢复请求重复发送 | 原恢复请求键返回同一恢复run，不创建另一轮处理 |

执行期间每5秒续约，租期30秒；后台每0.5秒扫描命令。每个运行绑定执行令牌和持检查点锁的连接。写工单事务取得运行状态锁，并验证令牌、执行锁和认证状态；失去执行权或已要求取消的run不能继续提交。原动作ID、审批哈希、业务事务和唯一执行回执继续保护工单效果。

显式取消run只停止这次处理，不会撤销已经提交的业务，也不自动撤销独立的动作审批记录。需要撤销草稿时继续使用已有动作取消接口。服务退出导致的任务取消会标记为中断，与用户主动取消区分。

模型调用开始和结束分别记录，完成调用尽早落库。进程退出时正在等待的供应商请求是否计费可能未知，`usage.recording_incomplete/inflight_calls` 会说明这一点，未知Token不补0。断线续读不会重做调用；显式恢复可能重做尚未完成检查点的节点，不能用SSE或本地数据库承诺外部模型供应商的物理请求恰好一次。

## 启动、测试与产物

仍从根 `.venv` 和根 `.env` 启动，无需为本步再建Python环境：

```dotenv
RUN_EXECUTOR_ENABLED=true
RUN_EXECUTOR_CONCURRENCY=2
RUN_MAX_SECONDS=600
```

并发范围1–4，单次执行时限1–1800秒；默认2个并发、600秒。`RUN_EXECUTOR_ENABLED=false` 可只接收排队命令，常规使用应保持true。根启动脚本会按原顺序准备数据库、检查本地模型和第19步服务，再启动API及聊天监督器。

```powershell
cd E:\smart-cs-multi-agent
.\.venv\Scripts\python.exe scripts\verify_durable_runs.py
.\.venv\Scripts\python.exe scripts\check_backend.py --isolated-modules
cd frontend
npm run build
npx playwright test
```

从0013迁移本步的备份与保持核对由一次性脚本 `scripts/apply_runs_schema.py` 完成；新环境仍按原foundation准备流程迁移到head。脚本不重建、删除或重新标注现有数据。

本机真实模型验收使用公开资料和合成订单 `ORDER-A-001`，只请求查询，增加聊天、运行、模型调用及认证审计记录：

- `.local/durable-runs/live-disconnect.json`：主动断开订阅后后台完成；同一请求键重试及事件回放未增加模型调用。
- `.local/durable-runs/live-queue.json`：禁用执行器时登记运行，重启启用后执行；排队取消的运行调用模型0次。
- `.local/durable-runs/live-crash.json`：供应商调用过程中强制结束经过核对的项目API进程，重启后先标记中断，显式恢复复用同一轮检查点，意图路由没有重复调用。
- `.local/durable-runs/postgresql-verification.json`：受限角色、隔离schema专项测试，包含取消阻止已审批写入、提交后取消仍保留回执等19项。
- `.local/durable-runs/frontend-e2e.json`：浏览器21项测试，覆盖真实HTTP流断开、携带游标重连、刷新续读、丢失提交响应、账号隔离、引用和原有布局交互。
- `.local/durable-runs/final-acceptance.json`：最终汇总，包含原记录逐行哈希、冻结资产、原索引保持、回归结果和API重启后回放检查。

故障验收脚本 `scripts/accept_runs_live.py` 会重启本地项目API并产生上述验收会话，适合开发验收，不应当作无副作用健康检查使用。它只操作经PID、命令行和可执行文件核对的本项目API进程，不停止本地BGE、数据库、Redis或其他应用。

下一步为第21步产品页面闭环：确认卡片、客服审批与分派、我的工单、知识上传与发布、后台任务进度等。本步只接入现有聊天界面的可靠提交和订阅逻辑。

### 最终验收结果（2026-11-15）

后端共331项检查：294项通过、37项环境条件跳过，无失败；隔离PostgreSQL专项19项全部通过；浏览器21项全部通过，无重试或不稳定项。真实模型的断线、排队重启、执行中进程退出及显式恢复场景均通过。

最终重启后再次读取既有运行和重放事件，模型调用记录没有增加。验收仅新增4个会话、4个轮次和5个运行（其中一个为恢复运行）；排队取消的会话只有用户消息。原记录和原检查点逐行哈希保持，订单、工单、审批及动作回执表未改动，冻结资产及11文档/547向量的活动索引保持。
