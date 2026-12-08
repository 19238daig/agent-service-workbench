# 第八步：订单业务服务与固定业务样例

本阶段已建立 `OrderRepository → OrderService → 只读 API/工具/Agent` 路径。订单归属、状态、金额、退款占用和申请时限均从数据库事实与版本化规则计算；模型只提出查询动作和订单号，不能指定订单主人、实付金额或可申请金额。

## 可以直接体验的例子

打开 <http://127.0.0.1:8000/>，使用第七步生成的 `customer-a` 登录。账号密码仍保存在本机 `.local/auth/bootstrap-accounts.json`，没有重置。

发送：

> 请只核验我的订单 ORDER-A-006 的退款申请条件和当前可申请金额上限，不要创建工单。

这张合成订单的实付为 **500.00 元**，已退款 **100.01 元**，已占用 **49.99 元**，当前剩余金额为 **350.00 元**。符合演示时限和商品状态时，后端返回申请金额上限 350.00 元。余额计算使用 Decimal，不使用浮点数；结果表示申请条件核验，不代表退款已审批或到账。

协作路径为：意图 Agent → Supervisor → 工单处理 Agent 调用订单服务 → 合规审查 → 汇总。协作面板显示只读查询/条件核验、订单号、决定和当前上限。只读动作不创建工单、改变订单、预占金额或触发支付。

`customer-b` 只有自己的两张样例订单，查询 `ORDER-A-006` 会被拒绝。管理员和客服也不自动拥有其他用户的订单。

## 订单事实与规则

`orders` 保留原字段，新增：

| 字段 | 含义与缺省值 |
| --- | --- |
| `shipped_at` / `delivered_at` | 发货/签收时间；未知为 NULL |
| `refunded_amount` | 已退款金额；未知为 NULL，不能当作零 |
| `refund_reserved_amount` | 已占用的退款金额；未知为 NULL，不能当作零 |
| `return_policy` | `standard_7d`、`excluded`、`unknown`；旧订单为 unknown |
| `return_condition` | `intact`、`not_intact`、`unknown`；旧订单为 unknown |
| `fact_version` | 事实版本，初始为 1；为后续受控更新预留 |

金额使用 PostgreSQL Numeric(12,2)/Python Decimal，对外使用两位小数字符串。新增检查约束限制非负退款、非负占用、两者之和不超过实付、发货与签收时间顺序、枚举及事实版本。NULL 表示没有相应记录，不能依靠模型补足。

这些约束使用 [PostgreSQL CHECK 约束](https://www.postgresql.org/docs/current/ddl-constraints.html)；金额映射采用 [SQLAlchemy Numeric](https://docs.sqlalchemy.org/en/20/core/type_basics.html#sqlalchemy.types.Numeric) 的 Decimal 处理。

规则版本：`synthetic-shop-refund-v1`。这是虚构店铺的演示业务规则，不是从公开法律参考文件推导的现实平台政策或法律结论。

| 条件 | 后端决定 |
| --- | --- |
| 必要事实缺失、时间矛盾或未来时间 | `needs_information`，不自动放行 |
| 已取消 | `denied` |
| 实付 − 已退款 − 已占用 ≤ 0 | `denied` |
| 待发货且事实完整 | `allowed`，上限为当前剩余金额 |
| 运输中 | `requires_review` |
| 已签收且标记为不适用标准退货规则 | `requires_review`，需核实其他申请依据 |
| 标准退货：签收后超过 7×24 小时 | `denied` |
| 标准退货：商品不完好 | `denied` |
| 标准退货：时限内、商品完好、余额为正 | `allowed`，上限为当前剩余金额 |
| 用户提出的申请金额超过计算上限 | `denied`，返回 `REQUEST_EXCEEDS_MAXIMUM` |

七日边界包含“恰好七日”，超过一微秒即超期。线上使用服务端当前 UTC 时间，测试注入固定时钟；客户端的 `as_of`、`user_id`、金额或所谓审批结果不能改变计算。该核验针对演示的无理由退款申请，其他质量争议不据此作裁决。

`remaining_paid_amount` 是事实余额；`maximum_refund_amount` 是当前自动核验规则允许的上限。人工核实、事实不足或不符合规则时，上限为 0.00，不能解读为对其他退款依据的最终否定。请求金额超上限时会拒绝本次金额请求，并仍展示规则计算出的上限。

## 仓储、接口与工具

- `repositories/orders.py`：只读仓储，每个 SQL 都限定服务端 owner ID，单单查询直接使用订单 ID 和 owner 条件。
- `services/orders.py`：分页、归属、金额校验、纯规则函数和确定性答复格式化。
- `schemas/orders.py`：事实、条件核验结果、分页和严格工具参数模型。
- `tools/orders.py`：两种只读工具；未开放原示例写工具。
- `agents/ticket_handler.py`：接入 `order_query` 和 `refund_eligibility` 只读动作，答复事实由订单服务格式化。

| API | 行为 |
| --- | --- |
| `GET /api/orders?limit=50&offset=0` | 本人订单、total/limit/offset/has_more；limit 为 1–100 |
| `GET /api/orders/{order_id}` | 本人单个订单事实；不存在和越权都返回 404 |
| `GET /api/orders/{order_id}/refund-eligibility` | 条件核验及原始事实快照；可选 `requested_amount=350.00` |
| `GET /api/tools` | 发现 `order_query`、`order_eligibility` 及参数 Schema |
| `POST /api/tools/call` | 根据当前登录身份执行只读工具 |

接口全部要求 Bearer 认证，继续使用第七步登录/刷新机制。条件核验响应包含 `decision`、`can_apply`、`reason_codes`、`missing_facts`、上限、余额、核验时间、截止时间、政策版本、事实版本和事实快照。

工具请求示例（仍需在请求头携带登录令牌）：

```json
{
  "name": "order_eligibility",
  "arguments": {
    "order_id": "ORDER-A-006",
    "requested_amount": "350.00"
  }
}
```

`order_query` 可带 order_id 直接查询，省略时支持 limit/offset；不会先扫描前 100 条再找订单。为兼容旧调用保留的 `order_query.arguments.user_id` 已废弃且不参与身份判断。`order_eligibility` 不接受 user_id、paid_amount、decision 等额外字段，金额必须为正的两位小数字符串；NaN、Infinity、浮点数、负数、零、超精度金额均被拒绝。

`order_query` 沿用列表型工具结果，不存在/越权返回空列表；单个订单和核验 HTTP 接口统一返回 404。查询工具不能隐式转换成建单动作。

在 Agent 分支内，已识别为 order_query/refund_eligibility 的只读意图也不能被后续字段提取模型升级成 create/update；这类无效提议退回澄清。完整动作计划及写入保护仍按后续阶段实现。

## 固定业务样例在哪里看

文件：`data/fixtures-demo-orders-v1/orders.json`；版本、来源、SHA-256 和固定参考时刻见同目录 `manifest.json`。

这些是明确标识的 AI 编写合成业务场景，不是真实订单，也不进入 RAG 知识索引或训练/评测金标准。原有 PDF/HTML 知识语料保持不变。

| customer-a 订单 | 场景 |
| --- | --- |
| ORDER-A-001 | 待发货 |
| ORDER-A-002 | 签收且在时限内 |
| ORDER-A-003 | 超过七日 |
| ORDER-A-004 | 运输中，人工核实 |
| ORDER-A-005 | 已取消 |
| ORDER-A-006 | 部分退款及占用，剩余 350.00 元 |
| ORDER-A-007 | 已全部退款 |
| ORDER-A-008 | 不适用标准退货规则 |
| ORDER-A-009 | 缺少售后事实 |
| ORDER-A-010 | 商品不完好 |
| ORDER-A-011 | 余额全部占用 |
| ORDER-A-012 | 恰好七日边界 |

customer-b 拥有 `ORDER-B-001`、`ORDER-B-002`。文件中的 owner 是稳定的样例占位符；入库时按本机已创建的 customer-a/customer-b 账号映射到服务端用户 ID，不接受前端指定归属。

样例参考时刻固定为 **2026-11-14 00:00:00 UTC**。文件中的 expected_decision/expected_maximum 只表示该时刻的规则预期；线上时间继续流逝，因此边界样例随后超期是正常行为。API 总会返回实际 evaluated_at，不能冻结线上时间来维持样例“通过”。

```powershell
.\.venv\Scripts\python.exe -m smart_cs.order_fixtures check
.\.venv\Scripts\python.exe -m smart_cs.order_fixtures seed
```

种子先验证清单和预期结果，只插入缺失订单，不重写已有金额、状态、事实版本或归属。发现同 ID 的订单属于其他用户或来源不符时，事务终止。缺少 customer-a/customer-b 时返回 demo_accounts_missing，不冒领其他用户的订单。日常启动在数据库准备后执行相同的增量种子。

## 迁移与验证

迁移版本为 `0006_order_facts`。本机原有 200 张订单及其他业务数据的旧字段逐表摘要保持一致，新增 14 张订单后总数为 214；工单及事件没有因只读核验增加。

执行前已创建 PostgreSQL 自定义格式备份并验证目录：

```text
.local/backups/pre-step-eight-20261114T062728Z/database.dump
SHA-256: d03217a7e7eaf9fa5955c53bc83e5c5cfa80e678dda2e4e9cf49b53a747ccc32
```

迁移、原有数据保留和两次种子执行结果见 `.local/orders/live-upgrade.json`。本阶段没有清理或重建正式业务表。

```powershell
.\.venv\Scripts\python.exe scripts/check_backend.py
.\.venv\Scripts\python.exe scripts/verify_core_schema.py
.\.venv\Scripts\python.exe scripts/verify_orders.py
.\.venv\Scripts\python.exe scripts/verify_orders_http.py --chat
```

`verify_orders.py` 在独立 schema 和无 public 写权限的临时账号下执行真实 PostgreSQL 测试，结束后核对正式库摘要并清理本次临时资源。覆盖固定场景、金额精度、七日微秒边界、未知/矛盾事实、跨账号、分页、100 条之后的单单查询、种子幂等和归属冲突、金额/时间约束、事务回滚、接口参数及 Agent 伪造金额/身份。

HTTP 验证使用本机受保护凭据文件，`--chat` 会调用真实模型。它核验订单、工单及事件的前后摘要，确保只读链路没有业务写入；新会话、运行和模型调用记录属于正常观测数据。结果见 `.local/orders/live-http-verification.json`。GitHub Actions 已加入订单 PostgreSQL 套件，未在远端运行。

## 后续边界

本阶段提供事实查询和条件预检查，没有实现真实资金退款、退款账本、订单修改、审批、预占或幂等执行。现有本人建单演示只登记服务申请，不代表符合条件或退款获批；第十四至十七步才会把动作计划、强制校验、确认/审批和幂等事务接成写入前的完整保护链路。工单仓储与服务的进一步拆分按第九步完成，订单页面按第二十一步扩展。


最终验收：后端全量回归 116 项、订单真实 PostgreSQL 套件 14 项、浏览器 14 项通过；最终只读意图防建单改动另通过针对性 Agent 测试。真实模型核验成功返回 350.00 元上限，订单、工单及事件摘要未改变。服务最终就绪检查和合并证据见 `.local/orders/final-runtime.json`、`.local/orders/final-acceptance.json`。
