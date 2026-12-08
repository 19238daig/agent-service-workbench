# 第16步：持久化确认、人工审批与图恢复

实施日期：2026-11-14。接续第14步类型化动作与第15步双阶段合规审查。

## 完成的行为

四个业务 Agent 保持不变。新增 `approval_gate` 是确定性控制节点，不调用模型。只有动作审查和出站内容审查均通过、正文绑定正确的写草稿，才会进入该节点。只读查询、知识问答、缺信息或审查拒绝的结果不进入审批等待。

```mermaid
flowchart TD
    A[意图路由 Agent] --> B[Supervisor 分派]
    B --> C[知识检索 Agent]
    B --> D[工单处理 Agent]
    D --> E[合规 Agent：动作审查]
    C --> F[合规 Agent：出站审查]
    E --> F
    F --> G[Supervisor 汇总已审正文]
    G --> H{有效写草稿?}
    H -- 否 --> Z[完成]
    H -- 是 --> I[保存不可变草稿 / interrupt]
    I --> J[发起人确认]
    J --> K{需要人工审批?}
    K -- 是 --> L[另一位客服或管理员审批]
    K -- 否 --> M[参数、事实、身份与期限复核]
    L --> M
    M --> N[服务端 Command resume]
    N --> O[ready：已审批，业务尚未执行]
```

使用 LangGraph `interrupt()` 保存等待位置，并用同一服务器线程的 `Command(resume=...)` 恢复；中断节点恢复时会从节点开头重放。因此，保存草稿使用轮次行锁和唯一约束，重放不重复生成草稿，也不产生业务副作用。[LangGraph 官方说明](https://docs.langchain.com/oss/python/langgraph/interrupts)

## 数据与约束

迁移 `0011_action_approvals` 新增两张表，扩展轮次和运行的 `waiting_approval` 状态。

| 表 | 持久化内容 |
| --- | --- |
| `action_requests` | 动作ID、发起人及角色、会话和轮次、工具、完整已审草稿、参数哈希、草稿哈希、审批要求、状态、有效期 |
| `approvals` | 用户确认或客服审批阶段、认证主体及角色、同意/拒绝、参数和草稿哈希、时间、审批有效期、内部备注 |

每轮最多一个写草稿，每个动作的每个审批阶段最多一条记录。草稿哈希覆盖动作、事实版本、动作审查、出站审查、正文、会话和轮次。模型和客户端不能选择身份、写入审批状态、修改期限或启用执行；确认请求只能包含 `parameter_hash`、`decision` 和可选 `note`。更改金额、原因、优先级或业务事实，需要重新生成和审查新草稿。

当前演示规则：草稿有效15分钟，每次人类确认/审批有效5分钟，且不超过草稿期限；重复同意不延长期限。高风险流程中，用户确认也必须在恢复时有效，客服不能通过延后审批延长用户授权。期限使用 UTC 保存。它们是本项目的工程配置约定，不代表行业标准。

所有写动作首先由发起人确认。普通草稿确认后为 `approved`；需要人工审批的草稿进入 `awaiting_staff`，由另一位 support/admin 审批。客服发起的状态流转也需要本人确认和另一位客服审批。普通客户不能读取客服审批队列或他人的动作。当前单组织本地演示允许客服查看已确认的人工审批队列，多组织分配仍属于后续扩展。

确认和审批使用动作行锁串行处理，同一确认并发提交只保留一条记录。重复同意可返回原记录，反向更改和另一人重放已有决定被拒绝。拒绝、撤销、过期、参数或业务事实变化、审查策略变化、发起人或审批人角色/账号有效性变化，均不能恢复为可执行状态。

`ready` 表示审批检查已完成，`execution_enabled=false`、`executed=false`。第17步才实现唯一动作的事务执行和结果查询；本步没有连接 Agent 业务写入、支付或实际退款。

## HTTP 接口

均需登录，主体来自服务端认证；响应设置 `Cache-Control: no-store`。

| 方法与路径 | 用途 |
| --- | --- |
| `GET /api/action-requests?limit=50&offset=0` | 本人的动作列表 |
| `GET /api/action-requests/{id}` | 本人的草稿、状态和审批记录 |
| `POST /api/action-requests/{id}/confirm` | 发起人同意或拒绝 |
| `POST /api/action-requests/{id}/cancel` | 发起人撤销尚未恢复的草稿 |
| `GET /api/staff/action-requests` | 已获发起人确认的客服待审队列 |
| `GET /api/staff/action-requests/{id}` | 客服查看待审草稿 |
| `POST /api/staff/action-requests/{id}/decide` | 不同客服同意或拒绝 |
| `POST /api/sessions/{session_id}/resume` | 发起人恢复原轮次，返回 SSE |

确认或审批的请求示例：

```json
{"parameter_hash":"从草稿接口返回的64位哈希","decision":"approve","note":"已核对展示的参数"}
```

拒绝使用 `decision: "reject"`。撤销只提交 `parameter_hash`。恢复请求体必须是 `{}`；服务器查找轮次和动作，不接受客户端传线程、检查点、草稿或 `approved=true`。`/api/actions/validate` 和 `/api/actions/review` 仍然只是预检与风险审查，不会创建人类审批记录。

聊天响应新增 `action_request`，包含草稿状态、期限和审批要求。历史详情会返回最新动作状态；原始草稿消息的元数据是当时的快照。暂停的运行状态是 `waiting_approval`，而不是失败。未确认时 `can_resume=false`；所需审批齐全且有效时为 true。恢复时保留原轮次，建立一次新运行，不重调规划和审查模型，并保存一条已审正文的恢复结果消息。当前恢复回复复用原已审正文，最新审批状态以 `action_request.status` 为准；确认交互卡片和客服产品页面按第21步建设。

拒绝、撤销或失效的等待轮次不会被自动重写或绕过；可以新建对话重新提供参数。读取历史和列表不会触发模型或办理业务。旧未完成轮次若不兼容新增审批契约，会明确要求新建对话，旧历史保留。

## 文件与验证

- `src/smart_cs/schemas/approvals.py`：严格请求契约。
- `src/smart_cs/services/approvals.py`：审批状态机、期限、绑定复核、确定性图节点。
- `migrations/versions/0011_action_approvals.py`：增量迁移；禁止直接降级丢失审批证据。
- `tests/test_approvals.py`：鉴权、篡改、过期、拒绝、撤销、并发及 PostgreSQL 检查点重建。
- `scripts/verify_approvals.py`：受限角色、一次性 schema 的 PostgreSQL 验证。
- `scripts/apply_approval_schema.py`：升级前备份、升级和原有数据/检查点指纹核对。
- `scripts/verify_approvals_local.py`：真实模型普通/紧急草稿、用户确认、客服审批与重启恢复验证。

本步验收结果写入 `.local/approvals/final-acceptance.json`。本地测试和远程 GitHub Actions 分开记录，不把已增加 CI 命令视为远程执行成功。

复核命令：

```powershell
.\.venv\Scripts\python.exe scripts/check_backend.py
.\.venv\Scripts\python.exe scripts/verify_approvals.py
.\.venv\Scripts\python.exe scripts/verify_conversations.py
.\.venv\Scripts\python.exe scripts/verify_compliance_reviews.py
```

真实 API 验证的 `prepare` 会生成两份合成业务草稿并记录人类确认，不写工单；随后重启本项目 API，再于审批有效期内运行 `resume`。不要将该验收脚本当作生产环境的自动审批器。


## 集成问题与修复记录

首次真实模型验收在 `approval_gate` 保存草稿后返回 WORKFLOW_FAILED，未写入工单。原因是原有图节点错误边界把 LangGraph 的 GraphInterrupt（属于 GraphBubbleUp）当成普通异常封装。已明确透传 GraphBubbleUp，并补充通过完整四 Agent 图、正式节点边界和 ChatService 的暂停/恢复回归。此前自定义小图的检查点测试不能单独证明完整图边界正确，现保留两种测试。首次失败报告保存在 `.local/approvals/http-first-attempt.json`，不作为成功验收。


## 最终验收结果

- 后端完整回归：256项，235通过、21项按条件跳过，0失败；跳过包括需要受限PostgreSQL入口或专用运行条件的测试。
- 审批专项覆盖14项；其中真实PostgreSQL检查点重新打开、完整四Agent图异常边界、并发确认和跨用户拒绝均单独验证，最终结果见验收JSON。
- 会话持久化PostgreSQL专项13项、双阶段合规PostgreSQL专项18项通过；使用一次性schema和受限数据库角色，正式表指纹不变。
- 普通和紧急两份真实模型草稿均进入等待；普通动作1条确认，紧急动作2条确认/审批。重启后原参数及审批仍在，恢复模型调用数均为0，结果均为ready且未执行业务写入。
- 迁移前完整备份已保存，旧业务行和检查点保留；冻结评测文件、业务范围契约、网上PDF/HTML来源校验通过。
- 本轮没有修改前端代码或重新构建；现有聊天页HTTP200、服务就绪。新增交互通过API验收，产品确认卡片与客服审批页仍属于第21步。
- 已增加CI审批专项命令，但没有提交或触发远程GitHub Actions；不宣称远程CI成功。
