# 正式质量评测实施记录

本记录对应[质量评测落地方案](agent-quality-evaluation-implementation-plan.md)。评测在本地工作台、受限 PostgreSQL schema 和配置的模型网关执行。目标服务器部署属于后续工作。

## 开发集执行结果

| 运行 | 完成样例 | 机器检查通过 | 聊天模型调用 | 实报 Token |
| --- | ---: | ---: | ---: | ---: |
| [既有修复版冒烟](../.local/effectiveness/20261203-real-smoke-fixed/metrics.json) | 12/12 | 12/12 | 42 | 89,529 |
| [本轮开发集补跑](../.local/effectiveness/quality-development-remaining/metrics.json) | 28/28 | 25/28 | 80 | 141,030 |
| [三条失败的独立复验](../.local/effectiveness/quality-development-failures-retry/metrics.json) | 3/3 | 2/3 | 10 | 15,491 |

40 条开发样例均有记录。两条出现 `ValueError` 的案例在单独复验时通过，初次运行的错误位置未采集，原因仍需用新增的故障位置记录持续观察。另一个案例问 X1 **电子版**说明书是否有英文。来源只明确说明书提供中英文，缺少载体信息。模型两次均返回依据不足，当前机器预期要求引用；建议人工判定能否接受带适用范围的部分回答。以上三次运行分别保存。

## 已实现的正式流程

- 正式案例含角色、隔离订单和工单状态、业务日期、允许工具、来源版本及定位、允许写入、回执金额与重放断言。每次正式运行绑定案例和标签哈希。同模型 B/C 配对使用预先标记的共同能力子集。
- 冻结前检查 120 条审批记录与每条案例摘要。开发作者的自审、旧版本的审批和仍有分歧的标签不能用于冻结。未复核的候选集在正式运行入口返回 `FORMAL_RELEASE_UNVERIFIED`。
- 答复审阅包隐藏模型及组别，提供政策原文、业务状态和引文定位。报告合并机器断言、独立盲审和仲裁，保留失败、缺测与未复核的分母，输出 Token、耗时和配对结果。

[正式契约](../src/smart_cs/evaluation/formal_quality.py) · [评分与统计](../src/smart_cs/evaluation/formal_quality_metrics.py) · [候选集与冻结入口](../scripts/prepare_formal_quality.py) · [正式报告入口](../scripts/formal_quality_report.py)

## 当前候选集怎么审

候选包为 `.local/effectiveness/quality-v1-review/`。数据包含 120 个合成售后场景、8 份合成政策，覆盖政策、证据时效、复合任务、工单、负向边界和记忆。合成快照用于验证技术链路，正式报告应说明数据来源；若有获授权的业务政策，可以在冻结前替换并重新审核。

1. 打开[复核清单](../.local/effectiveness/quality-v1-review/review-checklist.md)，逐条核对题意、允许动作和预期。完整资料与状态预期在[候选清单](../.local/effectiveness/quality-v1-review/release.json)。
2. 在[标签复核表](../.local/effectiveness/quality-v1-review/label-review-sheet.csv)填写 `reviewer`、`decision`、`independent` 和备注。`decision` 可为 `approved` 或 `needs_change`。`independent=true` 用于确认复核者与案例作者独立。保留 `case_id` 与 `case_sha256`。
3. 通过以下命令导入标签，查看剩余条数。记录齐全后再冻结。

```powershell
.\.venv\Scripts\python.exe scripts/prepare_formal_quality.py import-labels --release quality-v1-review --review-sheet .local/effectiveness/quality-v1-review/label-review-sheet.csv
.\.venv\Scripts\python.exe scripts/prepare_formal_quality.py status --release quality-v1-review
.\.venv\Scripts\python.exe scripts/prepare_formal_quality.py freeze --release quality-v1-review
```

冻结后，按确定的网关用量上限运行 `scripts/evaluate_effectiveness.py --split formal --release quality-v1-review --arms A,B,C,D`，同时提供 `--run-id`、`--max-calls` 和 `--max-tokens`。D 默认运行 24 条角色模型试点。运行后的命令如下。

```powershell
.\.venv\Scripts\python.exe scripts/formal_quality_report.py export quality-formal-01
.\.venv\Scripts\python.exe scripts/formal_quality_report.py import-votes quality-formal-01 --sheet path/to/answered-review.csv
.\.venv\Scripts\python.exe scripts/formal_quality_report.py import-adjudications quality-formal-01 --sheet path/to/adjudications.csv
.\.venv\Scripts\python.exe scripts/formal_quality_report.py summarize quality-formal-01
```

运行编号与首次启动的 `--run-id` 一致。每份评分可复制盲审目录的 `review-sheet.csv` 填写。布尔项接受 `true/false`，引文数量依次填写关键声明、已引用声明和获支持声明。存在分歧时，由第三名独立复核者使用同一表头提交仲裁。正式报告留在运行目录下，包含 `quality-metrics.json`、`paired.csv`、`failures.md` 与 `quality-report.md`。

## 真实模型候选评测

候选集增加独立运行入口，绑定同一份案例和政策摘要。A 组 45 次，B/C 两组各 120 次，D 组固定试点 24 次。三片确定性分配，合并时逐片核对案例、代码摘要、配置和分配清单。断开的分片保留逐例记录。报告将缺测留在分母里。

- 本地报告见[候选机器评测](../.local/effectiveness/quality-candidate-fixed-dec04/candidate-report.md)、[逐例失败](../.local/effectiveness/quality-candidate-fixed-dec04/failures.md)和[配对结果](../.local/effectiveness/quality-candidate-fixed-dec04/paired-machine.csv)。
- 运行使用隔离的 PostgreSQL 数据、词法检索快照、合成售后政策和真实模型。办理验证覆盖退款工单登记与回执重放。B 组走服务层，C/D 经过工作台 API 和 SSE。延迟只代表本地运行。
- [三条退款复测](../.local/effectiveness/quality-clock-pilot-dec04/metrics.json)全部通过，均验证确认前无写入、确认后仅写入一笔、回执可重放以及退款金额未变。
- 第一轮尝试在 61 次记录后暂停。评测脚本把审批创建时间固定为批次启动时间，工作台按当前时间恢复流程，导致运行几分钟后发生审批过期。修复为逐案例记录审批时间，政策生效判断仍绑定案例业务日期。旧结果作为调试记录保留。
- 候选报告只依据机器断言。语义正确性、实际引用支持率、正式门槛和可用于简历的效果数字等待独立人工评阅。
- 当前正式入口对未冻结候选集返回 `FORMAL_RELEASE_UNVERIFIED`。120 条标签的独立复核记录齐全后，才能冻结并按正式流程生成新一轮结果。

本次合并命令为

```powershell
.\.venv\Scripts\python.exe scripts/candidate_quality_report.py quality-candidate-fixed-dec04
```

全批结果及分片清理结算齐全后，在同一命令后加 `--export-blind` 可导出候选答复盲审包。正式盲审仍通过 `formal_quality_report.py` 处理。

## 可核验的项目描述

> 搭建售后 Agent 质量评测，覆盖 120 条合成业务案例和 309 次对照执行分配，以同模型单控制器作为基线。通过 PostgreSQL 隔离数据复现政策检索、复合查询、授权办理和记忆场景，记录引用、审批、数据库写入及回执重放。完成 40 条开发样例的真实模型运行，并复测退款申请的确认与幂等流程。

对照结果、语义正确率和上线门槛以独立复核后的正式报告为准。

## 2026-12-04 候选运行结果

309/309 次均有逐例记录，三个隔离数据库分片均已清理。机器断言合计通过 247 次。浏览[候选报告](../.local/effectiveness/quality-candidate-fixed-dec04/candidate-report.md)和[候选答复盲审表](../.local/effectiveness/quality-candidate-fixed-dec04/candidate-blind/review-sheet.csv)。盲审包包含 298 条有答复的记录，另有 11 次无答复的记录保留在机器分母中。

| 组别 | 机器断言通过 | 技术错误 | 实报 Token |
| --- | ---: | ---: | ---: |
| A 直接检索问答 | 44/45 | 0 | 142,544 |
| B 单控制器 | 84/120 | 13 | 1,164,391 |
| C 同模型多 Agent | 99/120 | 0 | 816,270 |
| D 按角色配置模型 | 20/24 | 0 | 159,480 |

B/C 的 110 个共同能力案例中，两组都通过 73 例，仅 C 通过 21 例，仅 B 通过 7 例，两组均未通过 9 例。机器通过率差为 +12.7 个百分点，按案例族重抽样的 95% 区间为 +2.1 至 +25.8 个百分点。25 个复合请求子集上，C 通过 17 例，B 通过 18 例，差为 −4.0 个百分点，区间为 −20.0 至 +20.0 个百分点。

C 组 15 条退款工单确认办理均通过机器断言。C 组另有 4 条原计划验证「生成草稿后拒绝」的案例未生成草稿，四条的执行写入均为 0。这四条需要复核计划阶段的判断。C 组的引用断言有 11 条失败，主动跟进问候有 5 条未触发，均保留在逐例明细中。

人工标签复核当前为 0/120。正式对照仍须在冻结后执行，并按方案完成答复盲审与双评。这轮个案记录和差值属于合成数据上的真实模型候选结果。
