# 第九步：工单仓储、业务服务、状态机与事件

在线工单链路已统一使用 PostgreSQL，通过 `PostgresTicketRepository → TicketService` 执行查询、人工登记、分派和流转。状态、版本和事件在同一事务中提交；聊天 Agent 只获得查询端口，不能直接建单或修改工单。

## 可以查看的固定样例

打开 <http://127.0.0.1:8000/>，使用本机 `customer-a` 登录，发送：

> 查询工单 TK-20261114-9A0001 的当前状态。

初始样例：

| 工单 | 所属账号 | 初始状态 | 初始分派 |
| --- | --- | --- | --- |
| TK-20261114-9A0001 | customer-a | created，版本 2 | support |
| TK-20261114-9A0002 | customer-a | processing，版本 3 | support |
| TK-20261114-9B0001 | customer-b | created，版本 1 | 无 |

这是三条明确标记的合成业务样例，分别包含 2、3、1 条对应事件，不代表真实客户请求。定义见 `src/smart_cs/ticket_fixtures.py`。重复启动只保留现有记录，不把用户后续修改重置成上述初始状态。

账号及密码仍保存在本机 `.local/auth/bootstrap-accounts.json`，没有重置。customer-b 和未分派的管理员不能读取 customer-a 的工单。support 登录后可通过 `/api/support/tickets` 查看已分派队列。

## 结构与运行边界

| 文件 | 职责 |
| --- | --- |
| `repositories/tickets.py` | PostgreSQL 查询、权限范围 SQL、行锁、版本 CAS 和事务内事件写入 |
| `services/tickets.py` | 业务状态机、角色权限、登记条件、分派与流转规则、查询能力输出 |
| `schemas/tickets.py` | 严格输入模型、工单与事件返回模型 |
| `api/main.py` | 当前登录主体注入、人工接口和查询接口 |
| `ticket_fixtures.py` | 三条固定合成工单与完整事件线的增量种子 |

`AgentTicketReader` 只提供查询方法，没有 create/transition/assign 方法，身份从本轮服务端认证上下文取得。模型输出中的 user_id、actor_role、source 或状态承诺不能改变访问权限。

原内存 `TicketStore` 仅保留给显式离线 Fake 模型基线；旧 `db/tickets.py` 现在是复用新事务仓储的离线测试兼容门面，不再被在线 FastAPI 或在线图注入。它需要明确的样例 owner，不提供无归属查询。线上认证或数据库不可用时不会回退到内存工单。

按实施顺序，Agent 的写入口要等第十四至十七步的动作计划、执行前审查、确认/审批和幂等事务完成后再开放。因此聊天中的建单提议当前只返回“尚未创建”的说明，界面也明确显示待人工登记。

人工登记接口只登记服务申请，不执行资金退款，不代表退款审批通过。`confirm_registration=true` 是本次人工登记请求的明确确认，不是第十六步的审批凭证，也不能作为自动工具绕过未来审批流程。

## 权限规则

| 主体 | 查询 | 分派 | 状态流转 |
| --- | --- | --- | --- |
| 工单本人 | 本人记录及事件 | 在活动状态选择可用客服或撤销分派 | created/resolved 时可关闭本人记录 |
| 已分派客服/管理员 | 分派给本人的记录及事件 | 无权替客户改派 | 按状态机处理已分派记录 |
| 未分派客服/管理员 | 不可读取他人工单 | 不可自行获得访问权 | 不可修改他人工单 |
| 其他客户 | 不可读取 | 不可分派 | 不可流转 |

这里的分派是工单本人对单条记录的明确授权，不是完整组织/租户权限系统。角色每次请求重新验证；撤销或更换分派后，旧客服后续查询和操作失去权限。管理员没有绕过归属的全局浏览权限。

`GET /api/support/staff` 仅向已登录用户提供可用客服/管理员的 ID、显示名与角色，帮助本人选择处理人员，不返回账号密码、登录会话或个人联系资料。

新人工登记仅支持 refund、complaint、general。refund 必须关联本人订单；已过期或存在争议的订单可以登记待人工处理的申请，登记本身不等于条件核验通过。旧财务类历史类型可读取，但不能通过新接口登记为本项目已开展的真实金融业务。

## 状态机

| 当前状态 | 允许的下一状态 |
| --- | --- |
| created | processing、pending_review、escalated、closed |
| processing | pending_review、resolved、escalated |
| pending_review | processing、resolved、escalated |
| escalated | processing、resolved |
| resolved | closed |
| closed | 无，终态 |

角色权限还会进一步收紧上述状态边：客户不能把自己设为“客服处理中”或“已解决”。created 不能直接跳到 resolved，closed 不能重新开启。响应中的 `allowed_transitions` 和 `can_assign` 根据当前主体、状态和分派关系计算。

## API

所有业务接口都要求第七步的 Bearer 登录身份；`/docs` 可用于本机人工联调。

| 接口 | 功能 |
| --- | --- |
| `POST /api/tickets` | 人工确认登记本人服务申请，返回 201 和 registration_only=true |
| `GET /api/tickets` | 本人列表，支持状态、limit/offset 和 total/has_more |
| `GET /api/tickets/{ticket_id}` | 本人或已分派记录 |
| `GET /api/tickets/{ticket_id}/events` | 相同权限范围的事件列表，支持分页 |
| `POST /api/tickets/{ticket_id}/assignment` | 本人分派/撤销；要求 expected_version 和 reason |
| `POST /api/tickets/{ticket_id}/transitions` | 受角色和状态机约束的流转；要求 expected_version 和 reason |
| `GET /api/support/staff` | 可选择的处理人员目录 |
| `GET /api/support/tickets` | 当前客服已分派队列，可按 status 过滤 |

人工登记请求示例：

```json
{
  "type": "refund",
  "priority": "medium",
  "summary": "合成售后申请：请核实退货事项",
  "details": "只登记申请，不执行实际退款。",
  "order_id": "ORDER-A-006",
  "confirm_registration": true
}
```

按登记返回的 ticket_id 和 version 操作，不要固定复制样例版本。本人分派时填写目录返回的真实 assignee_id：

```json
{
  "assignee_id": "目录中的客服ID",
  "expected_version": 1,
  "reason": "用户明确选择客服处理"
}
```

已分派的客服流转：

```json
{
  "target_status": "processing",
  "expected_version": 2,
  "reason": "客服开始核实服务申请"
}
```

上述版本仅对应“新登记后分派”的示意。实际提交必须使用最新读取的版本；每次分派、撤销和流转都会增加版本并产生一条事件。

写请求拒绝 user_id、actor_role、source 等额外字段，确认必须是 JSON 布尔值 true，不能用 1 或字符串代替。无权访问和不存在都返回 404；授权范围内的权限不足返回 403；无效输入返回 422；过期版本、非法状态边或重复分派返回 409。

`POST /api/tools/call` 仍不接受 ticket_create/ticket_transition，模型提议写入也不能使用人工接口作为自动执行工具。统一工具与 ActionPlan 的接入按第十四步实现。

## 事务、并发和事件

仓储使用 SQLAlchemy 事务上下文。流转和分派先在权限范围内锁定当前工单，再核对 expected_version 和业务规则，执行 `WHERE id = ... AND version = ...` 的 CAS 更新并写入事件；任一环节失败会回滚状态、版本与事件。

参考：[SQLAlchemy 事务上下文](https://docs.sqlalchemy.org/en/20/orm/session_transaction.html)、[PostgreSQL 行锁](https://www.postgresql.org/docs/current/explicit-locking.html)。

新增审计字段包括 ticket_version、actor_role、source、note、assignee_before/after。事件记录真正执行动作的主体：客户登记与分派、客服处理、客户关闭分别保留各自的 actor_id/role。唯一约束 `(ticket_id, ticket_version)` 防止同版本重复事件；角色、版本与人员外键也受数据库约束。

迁移 `0007_ticket_service` 为工单增加 assignee_id 和队列索引，为事件增加上述审计信息。旧事件的未知版本、角色和来源仍为 NULL，note 为空，不猜测历史操作者或制造历史顺序。查询先显示旧版未知序号事件，再按已知工单版本显示新事件。

expected_version 防止重复执行同一旧版本的修改，但不等同于完整建单幂等；网络失败后不要盲目重复登记。第十七步才提供动作 ID、唯一执行记录和提交后故障恢复机制。

## 验证和数据保留

```powershell
.\.venv\Scripts\python.exe scripts/check_backend.py
.\.venv\Scripts\python.exe scripts/verify_core_schema.py
.\.venv\Scripts\python.exe scripts/verify_tickets.py
.\.venv\Scripts\python.exe scripts/verify_tickets_http.py --exercise-manual-writes --chat
```

最后一个命令只新增一条明确标记的合成联调记录，验证登记、分派、合法处理、非法跳转、旧版本、关闭、事件主体和真实模型查询。首次查询可能因模型或审查失败而未完成；此时可用 `--reuse-created-case --chat` 复核已有记录，不重复建单。若报告包含已关闭的 created_ticket_id，先检查现有事件再决定后续操作。

停止并重新启动项目服务后，可检查已登记记录仍然存在：

```powershell
.\.venv\Scripts\python.exe scripts/verify_tickets_http.py --verify-restart
```

仅运行 `--chat` 时使用固定样例，只查询、不新建工单。`scripts/verify_local.py --chat` 也已改为只读检查。凭据仅从本机受保护文件读取，不输出 Token 或密码。

本地回归覆盖并发流转仅一次成功、分派与流转竞争、审计插入失败时回滚状态/版本、唯一版本约束、外键、撤销授权、实时角色变化、重连读取和 Agent 无写端口。PostgreSQL 测试使用临时 schema 和无 public 写权限的角色，结束后核对业务表摘要并清理本次测试资源。GitHub Actions 已加入工单套件，未在远端运行。

有效迁移备份：

```text
.local/backups/pre-step-nine-20261114T070833Z/database.dump
SHA-256: 1b153438ba4409bba5c8dec0fed71ac3699c70eaca43b8e3926da0f812c2750b
```

已校验备份目录，并在迁移和插入种子后逐表核对原有行摘要。迁移前的 501 条工单、501 条事件保持不变；新增固定样例后为 504 条工单、507 条事件。人工联调再增加一条工单和五条事件。订单仍为 214 条，没有因为工单流转改动订单或资金字段。

证据目录为 `.local/tickets/`：live-upgrade.json、postgresql-verification.json、live-http-verification.json、restart-verification.json 和 final-acceptance.json。

## 本阶段边界

本阶段完成工单业务持久化与人工服务接口，不包含真实支付退款、完整组织/租户模型、审批工作台或 Agent 写入。正式会话消息与 PostgreSQL 图检查点仍按第十步实施；React 人工处理页面按第二十一步完善。聊天中的记录来源和状态含义已明确，合规审查仍保留拒绝和失败时拦截的行为。


最终验收：后端全量 131 项、真实 PostgreSQL 工单套件 15 项、浏览器 15 项通过；只读参数投影的后续改动另通过两项针对性 Agent 检查。真实模型已查询到关闭状态，服务进程重启后五条事件仍可读取。最终保留性检查与迁移前业务摘要一致。合并报告见 `.local/tickets/final-acceptance.json`，当前业务数量为 214 条订单、505 条工单、512 条事件。
