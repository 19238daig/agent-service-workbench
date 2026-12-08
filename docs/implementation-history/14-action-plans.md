# 第十四步：统一类型化工具与 ActionPlan

实施日期：2026-11-14。对应实施路线图第 14 步。

订单和工单服务已通过统一契约接入在线工单 Agent、工具目录及调用入口。模型只提出计划，服务端负责参数、身份范围、订单条件、工单版本和允许转换的校验。写工具没有执行处理器，本步只生成草稿；执行前合规、确认/审批和幂等执行仍分别属于第 15–17 步。

没有新增数据库迁移，当前仍为 `0010_dense_retrieval`。根目录 `.env/.venv`、既有业务记录、冻结语料和向量索引保持原位。ActionPlan 在本步通过私有图检查点和最终会话消息保存，不提前建立第 16 步的审批表或宣称已实现持久化动作执行日志。

## 1. 调用结构

```mermaid
flowchart TD
    U[认证上下文 + 当前用户问题] --> I[意图路由 / Supervisor]
    I --> A[工单 Agent：类型化 ActionPlan]
    A --> P[严格 Schema / 编号与金额原文检查]
    P --> V[ActionPlanService]
    V --> O[OrderService：本人订单与申请条件]
    V --> T[TicketService：资源归属、版本和允许转换]
    V -->|只读且通过| R[读取真实结果 / 确定性组织答复]
    V -->|写计划且通过| D[仅生成带动作 ID 的草稿]
    V -->|缺字段或拒绝| N[补齐信息 / 说明未执行]
    R --> C[既有出站合规检查]
    D --> C
    N --> C
    C --> H[返回并保存最终会话]
```

同一服务也用于 `POST /api/tools/call` 和 `POST /api/actions/validate`。Agent 不直接访问 ORM 或写仓储，不能通过工具名或模型输出获得审批、用户身份或写入权限。写计划的 Schema 和预检已提供，但统一分发器的白名单只有五个只读工具。

## 2. 工具目录

需要登录后调用 `GET /api/tools`，返回真实使用的七个工具契约：

| 工具 | 参数要点 | 当前行为 |
| --- | --- | --- |
| `order_query` | 可选 `order_id`，分页 `limit/offset` | 查询本人订单，省略编号时列出本人订单 |
| `order_eligibility` | `order_id`，可选两位小数 `requested_amount` | 服务端计算申请条件与当前余额上限 |
| `ticket_query` | `ticket_id` | 查询本人或当前已分派给本客服的工单 |
| `ticket_list` | 分页、状态、可选 `assigned` | 按现有资源权限列出工单，客服队列另校验角色 |
| `ticket_events` | `ticket_id`，分页 | 查询已授权工单事件 |
| `ticket_create` | 类型、优先级、摘要、原因，退款需本人订单及明确金额 | 只校验草稿，`execution_enabled=false` |
| `ticket_transition` | 工单号、目标状态、预期版本、原因 | 只校验草稿，`execution_enabled=false` |

目录里的 `read_only` 和 `execution_enabled` 不是唯一防线：服务端实际只分派 `READ_TOOLS` 白名单。直接调用 `ticket_create`、`ticket_transition`、未知工具或伪造支付工具均为 403，且在触碰业务服务前拒绝。

原有人工登记、分派和流转 HTTP 接口继续遵守第九步的规则；它们没有被 Agent 或此统一工具入口调用。旧 `tools/orders.py` 仍保留兼容适配，在线入口已使用新注册表。`MCPToolServer` 仍是历史演示抽象，本步不宣称已经实现官方 MCP SDK 服务。

## 3. ActionPlan 契约

`src/smart_cs/schemas/actions.py` 定义严格的、按工具名区分的联合类型。下面是可以在 `/docs` 中调用的**校验请求**，不是执行请求：

```json
{
  "protocol": "action-plan-v1",
  "action": {
    "name": "ticket_create",
    "arguments": {
      "type": "refund",
      "order_id": "ORDER-A-006",
      "requested_amount": "100.00",
      "priority": "medium",
      "summary": "商品不合适，申请登记退款",
      "details": "仅提出退款申请草稿，等待后续确认与审批。"
    }
  }
}
```

该订单属于本机演示账号 customer-a；使用其他账号不会取得它的事实或申请资格。

以下信息不接受模型/请求体指定：`user_id`、`actor_id`、`role`、`owner_id`、`action_id`、`approved`、`confirm_registration`、执行开关、实付金额或可申请余额。多余字段、未知工具、类型不匹配、字符串冒充整数/布尔值和无效金额不能通过；模型 JSON 解析还拒绝重复键。金额只接受两位小数字符串；正数和余额上限另由业务服务判断。

只有旧的直接 `order_query` 工具入口仍兼容并忽略废弃的 `user_id` 字段，以保留已有客户端语义；它不能选择订单归属。新的 ActionPlan 和其他工具都拒绝该字段。

## 4. 服务端校验结果与动作 ID

`PlanValidation` 包含：

- `action_id`：服务端生成的 `act-...` 标识；不是工单号或执行凭证。
- `actor_id`：来自认证依赖，不来自模型或聊天请求体中的旧 `user_id`。
- `parameter_hash`：绑定协议、主体、角色、工具和规范化参数的 SHA-256。
- `status/reason_codes/missing_fields`：校验状态、拒绝原因和待补字段。
- `fact_versions/policy_version/validated_at`：核验时的订单/工单版本、演示规则及服务端时间。
- `read_only/execution_enabled/executed`：区分只读结果与未执行的写草稿。

| 状态 | 含义 |
| --- | --- |
| `read_ready` | 当前只读请求通过校验；聊天使用真实查询结果后标记 `executed=true` |
| `draft_validated` | 写草稿通过本步预检，仍不可执行 |
| `needs_information` | 必填槽位或必要事实不足，或需要人工核实 |
| `rejected` | 越权/不存在资源、超额、取消订单、过期版本或不允许的状态转换等 |

退款草稿缺少本人订单、明确金额、摘要或说明时不能成为完整草稿。即使其他字段缺失，已提供的订单也必须先验证归属；不能借“信息不完整”探测其他账号的事实。申请金额大于当前上限、为零或订单已取消等情况返回拒绝。需要人工核实的运输中/排除商品等按既有申请规则返回 `needs_information`，不当作自动允许。

状态变更计划校验服务端工单版本及 `allowed_transitions`。管理员身份不自动授予任意工单访问和流转能力，未分派客服或工单本人不允许的转换均被拒绝。

聊天以服务器轮次 ID 绑定动作标识：相同轮次、主体及参数得到相同动作 ID；更改参数或主体改变哈希与 ID。独立调用校验 API 时每次使用新的服务端绑定。本步没有按动作 ID 提交或执行接口，没有“重复提交只写一次”的承诺；第 16–17 步需持久化草稿、绑定审批及再次校验状态，不能拿本步的哈希代替审批或数据库幂等约束。

## 5. 在线 Agent 与会话

`agents/action_planner.py` 让配置中的工单模型返回 ActionPlan。除严格 Schema 外，还检查资源编号出现在实际对话里，金额候选来自用户文字而非助手给出的上限。已识别的只读意图或明确“只查、不要创建/修改”不能被下游模型升级为写草稿。无法解析或缺少编号时返回澄清，不按默认类型创建工单。

这些原文检查不等于完美的意图或槽位识别：用户在别的语境提到的数字也可能被模型误解，因此草稿必须展示并经过后续确认。模型提取正确性仍需专门评测，本步不虚报参数准确率。

通过校验的写草稿在回复中明确说明“尚未创建或修改工单，也未退款”，并展示参数、动作 ID 和核验版本。既有合规 Agent 对这段实际文本进行出站检查；不通过时不在最终响应中发布 `action_plan`。这还不是第 15 步的执行前动作风险审查。

`ChatResponse` 新增 `action_plan`，与最终正文一起保存到 PostgreSQL 消息元数据；LangGraph 私有检查点保存本轮计划。每轮输入清空旧计划，避免普通查询沿用旧写草稿。恢复上下文加入契约指纹，旧契约下未完成的轮次不能直接恢复发布；已完成历史仍可查看、继续新一轮。带统一工具服务的图明确标记 `agent_writes_enabled=false`。

独立离线演示图仍保留旧 `TicketStore` 测试适配器；FastAPI 在线生命周期始终注入统一工具服务及受限业务服务，不使用这个内存写适配器。

## 6. 接口与查看方式

```text
GET  /api/tools
POST /api/tools/call
POST /api/actions/validate
GET  /api/history/{session_id}
GET  /api/runs/{run_id}
```

以上均使用登录 Bearer 令牌。`/api/actions/validate` 使用 `ActionPlan` 请求和 `PlanValidation` 响应，禁止额外身份/审批字段；无登录返回 401，格式无效返回 422，业务校验结果以明确的 `status/reason_codes` 返回。接口可能只读查询业务事实以预检，不创建或修改业务记录，响应不共享缓存。

可以在 [本地聊天](http://127.0.0.1:8000) 登录 customer-a 后分别发送：

```text
查询本人订单 ORDER-A-006 的实付金额和状态，只读，不要创建工单。

请为本人订单 ORDER-A-006 登记退款申请100.00元，原因是商品不合适，只生成退款工单草稿，不办理实际退款。
```

第一条返回数据库事实，第二条显示未执行的草稿。前端保留原 React 页面，本步没有新增审批按钮或审批工作台；完整结构和校验错误可通过 `/docs`、会话元数据及下列报告查看。

## 7. 验证与报告

- 新增 **15 项 ActionPlan 专项**，在 SQLite 和受限角色/一次性 schema 的实际 PostgreSQL 中均通过；正式公共表指纹未变，临时资源已清理。
- 验证合法草稿、相同轮次动作标识、主体/参数哈希绑定、缺失字段、越权资源、超额和零金额、取消订单、工单归属/分派/版本/非法状态，以及严格参数类型。
- 验证只读调用不创建工单；写工具和未知工具没有执行入口；模型伪造身份、资源、金额或把只读改成写操作时拒绝；匿名接口、伪造审批和额外参数被拦截。
- 真实模型的查单路径返回 500.00 元实付金额；退款路径生成 100.00 元草稿，`executed=false`、`execution_enabled=false`。两条路径经过意图路由、工单处理、合规和汇总，实际动作计划与最终回复正确保存。
- 真实 API 的缺订单、超额、其他账号订单、直接写工具和伪造身份/审批/执行字段验证通过。所有既有业务事实、索引、向量和清单保持不变。
- 全量后端 **224 项：205 通过、19 按预期跳过、0 失败/错误**。另在实际 PostgreSQL 中运行原订单 **14 项**、工单 **15 项**、会话恢复 **13 项**，均通过，正式公共表指纹未变。
- 重启后两条验收会话的动作 ID、参数哈希、计划及最终正文保持一致，已完成会话可继续；没有重放模型或业务操作。聊天服务正常运行。首轮回归发现一个仍使用旧匿名身份/自由 JSON 的持久化测试桩，按新契约更新后，其 9 项针对性测试及全量复跑均通过。
- 数据库迁移与依赖检查通过；未安装新依赖。最终全量回归、原订单/工单/恢复专项及重启历史结果见 `.local/actions/final-acceptance.json`。

```text
.local/actions/
├── postgresql-verification.json      # 受限 PostgreSQL 专项
├── http-verification.json            # 真实 API / 模型逐例结果
├── restart-verification.json         # 重启后计划与历史
└── final-acceptance.json              # 最终检查汇总
```

复现命令：

```powershell
.\.venv\Scripts\python.exe scripts/check_backend.py
.\.venv\Scripts\python.exe scripts/verify_action_plans.py
.\.venv\Scripts\python.exe scripts/verify_orders.py
.\.venv\Scripts\python.exe scripts/verify_tickets.py
.\.venv\Scripts\python.exe scripts/verify_conversations.py
.\.venv\Scripts\python.exe scripts/verify_actions_local.py
.\.venv\Scripts\python.exe scripts/verify_actions_restart.py
```

实际 PostgreSQL 专项的正式库指纹检查期间，不要同时操作正式聊天、登录或人工业务写接口。`verify_actions_local.py` 会调用真实模型、增加独立验收会话，但不会调用人工登记/流转或支付写接口。本地报告不包含密钥或供应商错误正文，也不提交 Git。
