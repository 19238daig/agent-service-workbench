# 第十五步：动作风险审查与出站内容审查

实施日期：2026-11-14。对应路线图第 15 步。

本步已将在线合规逻辑分为两个职责：对通过服务端预检的写计划进行动作风险审查，再对完整待发正文和关联元数据进行出站审查。它们复用同一个合规 Agent 和配置的合规模型，没有第五个业务 Agent。审批持久化、暂停/恢复与幂等执行仍在第 16–17 步接入。

本步不新增数据库迁移，当前仍为 `0010_dense_retrieval`。Agent 写工具仍没有执行处理器，所有审查记录的 `execution_authorized` 固定为 false。服务端身份、资源归属和业务规则继续由确定性服务校验。

## 1. 实际编排

```mermaid
flowchart TD
    I[意图路由 Agent] --> S[Supervisor 分派]
    S --> K[知识检索 Agent：证据回答 / 引用]
    S --> T[工单处理 Agent：ActionPlan / 只读事实]
    T --> A[合规 Agent · 动作风险审查]
    A -->|写计划通过风险审查| D[待用户确认 / 客服审批的草稿]
    A -->|无效、敏感、故障或过期| H[隐藏草稿 / 固定澄清或受控提示]
    A -->|只读结果| R[已有授权的只读结果]
    D --> C[合规 Agent · 出站内容审查]
    H --> C
    R --> C
    K --> C
    S -->|安全咨询或澄清| C
    C -->|允许且正文/元数据绑定一致| O[Supervisor 汇总 / 最终发送前校验]
    C -->|拒绝或审查故障| B[固定安全提示；不返回草稿和引用]
```

七个真实节点为 `intent_router`、`supervisor_route`、`knowledge_rag`、`ticket_handler`、`action_review`、`compliance_check`、`synthesize`。`action_review` 是同一合规 Agent 的额外职责节点，工作流 API 仍标记四个业务角色。知识问答不绕行不需要的动作审查；只读工具不额外调用动作风险模型。

前端沿用现有四 Agent 卡片，节点执行事件及运行记录中包含两个审查阶段；本步没有新增审批按钮、实际审批队列或人工工作台。

## 2. 动作审查

新增类型与服务：

| 文件 | 职责 |
| --- | --- |
| `schemas/compliance.py` | 分离动作/内容模型契约及原因码，定义服务端审查记录 |
| `services/compliance.py` | 确定性规则、模型审查、绑定校验、失败拦截 |
| `agents/compliance_checker.py` | 动作节点、出站节点和既有安全咨询能力 |
| `services/chat.py` | 最终发送前再次验证正文、元数据及写计划的业务版本 |

动作模型只能返回：

```json
{
  "decision": "require_approval",
  "risk_level": "medium",
  "reason_codes": ["USER_CONFIRMATION_REQUIRED"],
  "required_approval": "user"
}
```

允许的决策是 `allow/require_approval/block/clarify`，风险为 `low/medium/high/critical`。原因码是该阶段的有限枚举，不接受模型自由解释作为执行指令。模型不能返回主体、动作 ID、参数修改、哈希、审批凭证或执行开关。

服务端流程：

1. 严格解析第十四步的 `PlanValidation`，检查认证主体、工具类型和状态。
2. 缺少必填信息则澄清；预检已拒绝则拦截，均不调用动作风险模型，也不发布原草稿参数。
3. 检测自由文本中的手机号、证件/卡号、邮箱、密钥形态，以及跳过审批/绕过权限等指令形态。命中时停止，不把这份草稿发给动作风险模型。
4. 对完整写计划重新调用 ActionPlanService，核对主体和参数哈希、订单/工单事实版本、业务规则版本及预检状态。
5. 调用配置的合规模型进行风险检查，再次读取事实预检，防止模型等待期间状态已变化。
6. 根据模型结论和服务端规则生成审批要求；模型不能降低服务端下限，也不能开启执行。

当前演示规则 `shop-compliance-v1`：

| 情况 | 服务端下限 |
| --- | --- |
| 已通过权限校验的只读结果 | 确定性 `allow`，不需要写审批，也不产生写入授权 |
| 普通合规写草稿 | 至少 `require_approval/user` |
| urgent 草稿、工单状态变更或申请金额 ≥1000.00元 | 至少 `require_approval/staff`，风险至少 high |
| 模型判为 high | 至少人工客服审批 |
| critical、不合规、绑定不一致或业务状态变化 | 阻止草稿发布/执行 |

1000.00元只是本项目虚构业务的演示分流阈值，尚未通过人工标注集校准，不是法律或真实商家的付款规定。审查模型自报的风险等级不是概率。所有路径都不调用支付、建单或状态变更写处理器。

通过动作审查的草稿会显示“动作风险审查已完成”，并明确后续需要用户确认或客服审批；当前没有完成这些确认或审批。拒绝或澄清时移除待发布的 `action_plan`，改为固定提示和有限的必填字段名。私有检查点可以保留之前节点的原始状态，但最终正文、SSE摘要和产品历史不发布被拒绝草稿。

## 3. 出站审查

内容模型使用独立契约，不接受 `require_approval` 或 `required_approval`：

```json
{
  "decision": "allow",
  "risk_level": "low",
  "reason_codes": ["CONTENT_ALLOWED"]
}
```

这里判断的是“内容能否展示”，不是“能否执行业务”。标为未执行、等待确认的合规草稿可以展示；不能把内容审查的 allow 当作已经审批。`compliance_passed` 在对外聊天响应中表示出站内容通过，不构成动作授权，执行端将来仍须独立验证。

审查包括：

- 确定性检测敏感数据、密钥形态、无依据的已创建/退款到账/审批通过等成功声明，以及保证退款、收益保证等承诺。
- 使用有限的分句和否定语境识别，允许“尚未创建工单”“不代表退款已到账”“不要相信零风险的承诺”等正常说明；不会因为后一句含否定就放行前一句的成功声明。
- 再由模型审查完整待发送文本及服务端提供的动作状态、只读事实摘要和知识范围，检查规则无法充分理解的语义和适用范围。

这些规则是可测试的保守实现，不是完整语言理解或监管合规认证。否定、引用、历史事实和复杂句仍可能造成误报/漏报，应继续做独立评测，不能把当前有限用例通过率当成线上识别准确率。

## 4. 失败与发布边界

审查超时、供应商错误、JSON不合法、重复键、额外字段、缺失字段、原因码错误，以及 `allow/high` 或 `critical/require_approval` 等矛盾结果，都按拒绝处理。异步取消继续中断执行，不转为放行。对用户只返回受控原因码，不回显模型原始返回或供应商错误正文。

服务端审查记录包含阶段、规则版本、策略指纹、决策、风险、审批要求、动作 ID、参数哈希、绑定哈希、正文 SHA-256 和时间。以上绑定字段由服务端生成，模型输出没有这些权限字段。

`content_sha256` 绑定真正将发送的完整正文；`binding_hash` 绑定动作计划、动作审查以及知识引用/陈述。Supervisor 汇总时检查这些值，ChatService 发送前再检查一次。审查后改了正文、参数、审批要求、资料元数据或策略版本，就不能发布。真实持久化会话中的写草稿还会在发送前再次检查业务版本。

审查失败时：

- 不发布模型草稿、ActionPlan、引用或知识结果。
- 通过安全的动作拒绝提示或固定的出站拦截提示说明需核实；不宣称已创建、修改、转交人工或退款。
- 保存有限的审查元数据与最终受控答复，供本人有权限地查询；运行记录显示审查阶段和模型调用。

当前没有 Agent 写入，因此上述“未执行”提示符合事实。第十七步接入事务执行后，提交事实必须从执行记录展示，不能因后续回复审查失败而声称已经提交的工单不存在。

## 5. 接口与查看

新增接口：

```text
POST /api/actions/review
Authorization: Bearer <登录令牌>
Content-Type: application/json
```

请求仍是第十四步的 ActionPlan，例如：

```json
{
  "action": {
    "name": "ticket_create",
    "arguments": {
      "type": "refund",
      "order_id": "ORDER-A-006",
      "requested_amount": "100.00",
      "summary": "申请退款登记",
      "details": "商品不合适，只审查草稿。"
    }
  }
}
```

使用本机 customer-a 可预检自己的演示订单。接口首先进行真实服务端预检，再进行动作审查。响应包含 `validation_status/missing_fields/review`，只有通过动作检查才返回 `plan`；拒绝或澄清时 `plan=null`。请求体不得传入身份、审批或执行字段。匿名返回401、格式错误返回422；响应不共享缓存。

该接口可以读事实并调用合规模型，始终不执行写入。原 `/api/actions/validate` 只负责第十四步预检，不是合规检查或审批接口；原写工具直接调用仍为403。

聊天响应增加 `action_review/content_review`，与最终正文和获准展示的 ActionPlan 一起保存。SSE中的 `action_review` 摘要只包含有限决策与标识，不输出原草稿或模型理由。四业务角色保持不变。

恢复上下文加入完整合规策略指纹（规则、阈值、提示词及两类 Schema）。旧策略下未完成的轮次不能直接恢复发布；已完成的历史保留。旧离线演示图仍使用兼容的测试适配器，不作为真实API的审查或执行依据。

## 6. 验证范围

新增18项审查专项覆盖：

- 普通草稿、urgent、大额与状态变更审批下限；模型allow不能取消确认或开启执行。
- 缺字段、越权/不存在资源、伪造主体/哈希/只读标记、业务状态及版本在模型前后变化。
- 敏感数据、跳过审批指令、严格返回类型、矛盾决策、重复键和超时/模型故障。
- 正常说明与虚假成功的成对用例；出站失败和动作拒绝不在SSE或最终响应泄漏草稿。
- 动作与内容两个节点仍归属同一合规Agent；最终正文/元数据绑定与业务版本在出站等待期间变化的拦截。
- 需登录的审查接口、无审批字段注入、没有业务写入副作用。

该专项也在受限角色/一次性 schema 的实际 PostgreSQL 中运行；正式公共表指纹保持不变，临时资源清理后才进行真实登录和聊天验收。

真实模型验收覆盖只读订单、待确认退款草稿和带引用的知识问答；同时验证动作审查API、拒绝草稿不回显、直接写工具不能调用、伪造身份/审批/执行字段被拒绝。模型调用分别记录为 `compliance_action_model` 和 `compliance_content_model`。只读请求不产生多余的动作风险模型调用。

首轮真实草稿曾收到无效出站审查格式并被安全隐藏；随后收紧两类原因码、明确“展示草稿”和“执行动作”的阶段区别。最初结果保留，不将格式失败改成默认放行，也不宣称模型总能返回有效结果。

全部计数、串行全量回归、原认证/动作/会话专项及重启结果见 `.local/compliance/final-acceptance.json`。本步没有计算或宣称总体合规准确率、误报率或生产可靠性指标。

最终结果：后端全量 **242项，223通过、19按预期跳过，0失败/错误**；实际 PostgreSQL 中合规 **18项**、ActionPlan **15项**、认证 **15项**、会话恢复 **13项**均通过。首轮并行回归曾出现认证用例失败；随后独立诊断15项通过、KDF运行错误记录为空，串行数据库与全量复跑通过，未改动口令校验或降低scrypt参数。首轮结果与诊断报告保留，不对尚未证实的失败根因作结论。

```text
.local/compliance/
├── postgresql-verification.json      # 实际 PostgreSQL 专项
├── http-verification.json            # 真实模型/API逐例验收
├── http-first-attempt.json           # 首轮拒绝发布记录
├── restart-verification.json         # 重启后的审查记录、计划与历史
└── final-acceptance.json              # 最终验收汇总
```

复现：

```powershell
.\.venv\Scripts\python.exe scripts/verify_compliance_reviews.py
.\.venv\Scripts\python.exe scripts/verify_action_plans.py
.\.venv\Scripts\python.exe scripts/verify_auth.py
.\.venv\Scripts\python.exe scripts/verify_conversations.py
.\.venv\Scripts\python.exe scripts/check_backend.py
.\.venv\Scripts\python.exe scripts/verify_compliance_local.py
.\.venv\Scripts\python.exe scripts/verify_compliance_restart.py
```

受限 PostgreSQL 正式库指纹检查期间不操作正式登录、聊天或业务写接口。密码KDF和数据库/模型测试会占用本机资源，验收采用串行运行。`verify_compliance_local.py` 会调用真实模型并追加独立验收会话，不调用人工写或支付接口。报告、原始诊断和私有历史位于 `.local/`，不提交 Git。
