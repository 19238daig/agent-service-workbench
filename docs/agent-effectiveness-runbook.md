# 真实效果评测运行手册

本手册记录 [批次 6 方案](agent-real-world-effectiveness-plan.md) 的实际执行入口与证据范围。当前执行器使用合成政策和账号，调用真实的模型网关。运行结果用于开发复验。

## 运行与复核

在项目根目录准备现有的 Python 环境、可连接的本地 PostgreSQL 和模型配置。管理员连接必须指向回环地址。执行器新建权限受限的临时 PostgreSQL schema，导入本轮合成资料，完成后清理。运行数据没有使用现有业务表或知识库的内容。工单用例使用隔离账号模拟用户确认与独立审批，只验证本地工单和回执。

```powershell
.\.venv\Scripts\python.exe scripts/evaluate_effectiveness.py --run-id batch6-smoke --arms D --max-calls 96 --max-tokens 400000
.\.venv\Scripts\python.exe scripts/export_effectiveness_review.py batch6-smoke
```

- `--arms D` 使用配置中的四个模型角色。`--arms A,B,C` 运行三种基线和编排对照。A 只参加政策与无依据题，B 和 C 使用同一个决策模型以及共同审查模型。
- `--split development` 选择 40 条开发候选，默认 `smoke` 选择其中的 12 条。可以重复传入 `--case-id` 选取诊断子集。
- 每个运行目录记录代码摘要、模型角色、配置预算、业务日期、合成资料及案例。相同运行标识仅接受同配置和代码，已落盘的案例不会再次向网关发送请求。看到中断记录时先核对供应商用量，再发起新的运行；首轮记录留档。
- 逐例输出保存在 `.local/effectiveness/<run-id>/rows/`，`metrics.json` 汇总机器检查。`blind-review/packets.jsonl` 用于盲审，复核者在 `review.jsonl` 填写结论。`arm-map-private.jsonl` 用于合并结果，交给评测组织者保管。

[运行入口](../scripts/evaluate_effectiveness.py) · [开发案例](../scripts/effectiveness_cases.py) · [盲审导出](../scripts/export_effectiveness_review.py)

### 如何解读数字

机器检查判断可见结果、预期引用、任务工具及数据库效果。无依据题是否澄清到具体缺项、每条关键事实是否真正由引用支持，由盲审评分。模型调用超时单列，即使应用返回了合规提示，原调用仍记为失败。

C 和 D 通过 FastAPI 登录、持久运行 API、LangGraph 检查点与 SSE 回放处理案例。A 和 B 在同样的隔离资料和权限下，通过控制器与服务层执行。当前环境是在同一进程中执行请求和读取事件，用于验证业务路径。ECS 端到端延迟和容量需在实际部署上另测。

### 进入正式评测前

需要完成 120 条冻结验收案例的独立复核，并准备有权供模型读取的正式知识快照。开发样例和调试失败记录保留用于排查。评分阈值与模型配置随正式集一并签定。通过质量门槛后，再进入独立 ECS 部署的并发、真实模型延迟和回退验收。

## 2026 年 12 月 3 日开发验收

最初用配置中的四个角色模型跑 12 条真实网关冒烟，8 条通过机器检查。失败是换货运费未找到可发布引用、退款申请未形成可确认草稿、拒绝流程未完成和主动跟进未显示。在失败调用中观察到模型超时；合规服务按原规则拦截，保留日志。

路由提示改为可通过现有 Schema 的具体例子，明确区分创建原因 `details` 与变更理由 `reason`，保留原文定位和服务端校验。中间复验发现主动跟进已返回本人正确工单，旧检查读取了不适用于该路径的节点列表。最终改用对外返回的 `memory_trace` 与可见工单共同判定。两次调整各自保留首次与复验结果。

| 指标 | 初次全量冒烟 | 修复版全量冒烟 |
| --- | ---: | ---: |
| 通过机器检查的案例 | 8/12 | 12/12 |
| 实际聊天模型调用 | 35 | 42 |
| 实报 Token 完整的调用 | 32/35 | 42/42 |
| 单案例本地耗时中位数 | 35.80 秒 | 37.18 秒 |
| 需独立人工复核 | 12 | 12 |

修复版中，用户确认后只生成一张工单和一份回执，重放返回原回执。拒绝样例执行次数为 0，越权样例未显示目标订单的隔离字段。合成业务结果通过真实工作台 API、真实 PostgreSQL 和真实模型得到。修复版共实报 **89,529 Token**，单案例耗时约 16.5–49.7 秒。耗时包含本地 HTTP 测试入口、执行与回放；该速度仍需作为后续优化对象。已通过有限任务 6 项、复合任务 15 项、语义层 6 项和评测工具 4 项检查，另有 1 项专门的 PostgreSQL 回归在离线套件中跳过。

[初次汇总](../.local/effectiveness/20261203-real-smoke-d/metrics.json) · [修复版汇总](../.local/effectiveness/20261203-real-smoke-fixed/metrics.json) · [修复版盲审材料](../.local/effectiveness/20261203-real-smoke-fixed/blind-review/packets.jsonl)

### 同模型对照试跑

首次 A/B/C 试跑中，单控制器的三个案例受输出契约歧义影响。加入符合其工具契约的例子后，用同样三条复验。B 和 C 的决策模型与合规模型各自一致，资料和业务快照保持相同。

| 组别 | 通过机器检查 | 聊天模型调用 | 实报 Token |
| --- | ---: | ---: | ---: |
| A 直接检索问答 | 1/1 | 3 | 5,288 |
| B 单控制器 | 3/3 | 17 | 44,448 |
| C 同模型多 Agent | 3/3 | 13 | 27,646 |

B 和 C 在这三个样例的通过数相同。C 的调用和用量更低，正式评测需要验证该趋势能否复现。A 只跑了其中一道政策题。两组试跑均留存逐例数据和待人工复核结果。

[首次试跑](../.local/effectiveness/20261203-paired-pilot/metrics.json) · [对照复验](../.local/effectiveness/20261203-paired-corrected/metrics.json) · [待人工复核材料](../.local/effectiveness/20261203-paired-corrected/blind-review/packets.jsonl)
