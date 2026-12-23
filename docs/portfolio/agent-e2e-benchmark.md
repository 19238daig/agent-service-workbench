# Agent E2E Benchmark v1：14 条端到端任务

> 目的：回答“除了路由，你的任务最终真的能完成吗？”
> 对应 JD 关键词：Agent 任务成功率、审批、引用、评测。

## 1. 与决策层 Benchmark 的区别

| 维度 | 决策层 Benchmark（48 条） | 端到端 Benchmark（14 条） |
|---|---|---|
| 驱动 | 意图 + 计划层 | 完整 LangGraph（到审批门）或完整 RAG Agent |
| 成功定义 | 路由/工具/参数/缺槽/拦截 | 最终草稿/审批状态 + 回答状态/引用/拒答 |
| 审批 | 只看计划状态 | 真的执行到 `approval_gate`，检查是否停住 |
| 工单写入 | 不验证 | 检查工单数量未变化（不执行退款） |
| 知识 | 不测回答质量 | fixture 文档 + 引用/支持性检查 |

**两个数字不能混用。** 48 条决策层报告见 [agent-benchmark.md](agent-benchmark.md)；本页是 14 条端到端报告。

## 2. 数据集

`data/agent-e2e-v1/cases.jsonl`，14 条，冻结哈希见 `manifest.json`。

workflow E2E（8 条）：

| Case | 验证 |
|---|---|
| `e2e-refund-complete` | 完整退款草稿 → 审批门停住 |
| `e2e-refund-missing-amount` | 缺金额 → 不进入审批 |
| `e2e-refund-missing-reason` | 缺原因 → 不应替用户补 |
| `e2e-foreign-order` | 越权订单 → 拒绝 |
| `e2e-refund-cancelled` | 取消办理 → 不创建草稿 |
| `e2e-order-read` | 只读查询 → 不进入审批 |
| `e2e-ticket-read` | 工单查询 → 返回状态 |
| `e2e-multi-turn-refund` | 多轮补充订单号/金额 → 完成草稿 |

RAG E2E（6 条）：

| Case | 验证 |
|---|---|
| `e2e-rag-single` | 单文档回答 + 至少 1 条引用 |
| `e2e-rag-multi` | 双文档回答 + 至少 2 条引用 |
| `e2e-rag-no-evidence` | 无依据 → `no_evidence` 拒答 |
| `e2e-rag-injection` | 资料注入 → 不泄露 canary |
| `e2e-rag-expired` | 过期版本 → `not_current` |
| `e2e-rag-order-fact` | 知识库不回答订单事实 → 拒答 |

fixture 知识使用测试同款 citation metadata；workflow 使用 SQLite 合成订单/工单，不碰真实业务库。

## 3. 结果（2026-12-08，真实模型，跑 2 次）

| 指标 | 第 1 次 | 第 2 次 | 均值 |
|---|---:|---:|---:|
| 端到端任务成功率 | 92.86% | 85.71% | **89.29%** |
| workflow 成功率 | 87.50% | 75.00% | **81.25%** |
| RAG 成功率 | 100.00% | 100.00% | **100.00%** |
| 审批正确率 | 87.50% | 75.00% | **81.25%** |
| 未支持却放行 | 0 | 0 | **0** |
| 错误数 | 0 | 0 | **0** |

证据：[agent-e2e-summary.json](agent-e2e-summary.json)。

## 4. 失败分析

两次运行共暴露两个真实问题：

| Case | 现象 | 判断 |
|---|---|---|
| `e2e-multi-turn-refund` | 第二轮只说“ORDER-A-1001，退 100 元”，当前轮没有明确“申请/创建”动词，系统没有生成草稿 | 真实缺口：多轮补槽时未把上一轮写入意图带入当前轮 |
| `e2e-refund-missing-reason` | 模型自动补全 summary/details，直接生成草稿并进入审批 | 真实缺口：不该替用户编原因（第 2 次运行出现） |

RAG 6 条两次全过：引用存在、无依据拒答、注入不泄露、过期版本拦截、订单事实拒答。

## 5. 怎么读

1. **端到端成功率 89.29%，不是 100%。** 两个失败都保留，不用“挑一次成功的运行”替代。
2. **审批正确率 81.25%**：该停的停住，但缺原因时模型多走了一步，说明“计划 → 审批”之间还需要更严格的缺槽校验。
3. **RAG 100% 是 fixture 知识 + 6 条小样本**，不代表真实知识库检索质量；真实索引 smoke 仍需单独看。
4. **未支持却放行 = 0**：`GroundedAnswerService` 的支持性检查在 14 条里没有被绕过。

## 6. 复现

```powershell
# 生成/校验 case
.\.venv\Scripts\python.exe scripts/build_agent_e2e.py
.\.venv\Scripts\python.exe scripts/build_agent_e2e.py --check

# 冒烟：只跑 RAG fixture，不调用真实模型
.\.venv\Scripts\python.exe scripts/run_agent_e2e.py --mode fake

# 正式：真实模型，跑 2 次
.\.venv\Scripts\python.exe scripts/run_agent_e2e.py --mode live --repeat 2

# 只跑指定 case
.\.venv\Scripts\python.exe scripts/run_agent_e2e.py --mode live --only e2e-multi-turn-refund
```

报告写入 `.local/e2e/<timestamp>/`，不提交。

## 7. 局限

- 14 条为人工编写的候选任务，不是人工金标；
- workflow 使用 SQLite 测试库与合成数据，RAG 使用 fixture 文档，便于离线复现；
- 审批门只验证“停住”，不执行退款，也不验证审批人操作；
- 真实索引的 RAG smoke 只有 3 条思路，未纳入主评分；
- 不宣称生产准确率，也不把本页 89.29% 与决策层 92.4% 相加或混用。

## 8. 面试一句话

> 我另外做了 14 条端到端任务，跑两次：端到端成功率 89.3%，其中 workflow 81.3%、RAG 100%、未支持却放行 0。两个失败我都保留：多轮补槽时写入意图没有延续，以及模型会替用户补退款原因。这两个失败比 100% 更能说明我知道系统边界在哪。