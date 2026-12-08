# 贡献边界与面试核对清单

> 配套：[贡献矩阵](../portfolio/contributions.md)
> 用法：面试前逐项打开、运行、口述；不能只背结论。

## 1. 十个能现场打开并解释的文件

| # | 文件 | 要讲清什么 |
|---|---|---|
| 1 | `src/smart_cs/agents/supervisor.py` | 为什么确定性 Supervisor，而不是让 LLM 自由规划 |
| 2 | `src/smart_cs/services/actions.py` | 计划与执行权如何分离，7 个工具如何授权 |
| 3 | `src/smart_cs/services/approvals.py` | 审批门、turn 绑定、幂等 |
| 4 | `src/smart_cs/retrieval/dense.py` | 权限/版本过滤为什么在排序前 |
| 5 | `src/smart_cs/retrieval/grounding.py` | 逐字引用、支持性检查、失败关闭 |
| 6 | `src/smart_cs/benchmark/runner.py` | 48 条决策层 Benchmark 怎么判分 |
| 7 | `src/smart_cs/benchmark/e2e_runner.py` | 14 条端到端 Benchmark 怎么跑完整图 |
| 8 | `src/smart_cs/prompts/registry.py` | Prompt 版本如何解析、哈希、记录 |
| 9 | `src/smart_cs/mcp/server.py` | 为什么只暴露 3 个只读工具 |
| 10 | `scripts/demo_full_trace.py` | 如何用 Phoenix 看一次完整 trace |

## 2. 五个能现场运行的命令

```powershell
.\.venv\Scripts\python.exe scripts/build_agent_benchmark.py --check
.\.venv\Scripts\python.exe scripts/build_agent_e2e.py --check
.\.venv\Scripts\python.exe -m unittest tests.test_agent_benchmark tests.test_agent_e2e
.\.venv\Scripts\python.exe -m unittest tests.test_mcp_server tests.test_prompt_registry
.\.venv\Scripts\python.exe scripts/run_agent_e2e.py --mode fake
```

## 3. 三个“我知道它失败在哪”的案例

1. **多 Agent 完成率没有高于单 Agent**：旧 12 条对照 A1 10/12、当前多 Agent 6/12；新的 48 条 Benchmark 里 single 44.4%，current 92.4%，但这是“单控制器 vs 多角色+守卫”的组合差异，不能单独归因。
2. **缺原因时模型会替用户补**：端到端 `e2e-refund-missing-reason` 第二次运行直接生成草稿并进入审批；决策层同名 case 也出现过。
3. **多轮补槽时写入意图不延续**：`e2e-multi-turn-refund` 第二轮只说“ORDER-A-1001，退 100 元”，系统没有生成草稿。

## 4. 三个“我没有做”的边界

- 没有训练/微调实操（QLoRA/DPO 计划中，等 GPU）；
- 没有生产流量、真实用户、真实支付；
- 没有独立从零原创整个系统：上游四 Agent 骨架 + AI 辅助 + 本地扩展。

## 5. 60 秒口述

> 这个项目是在上游四 Agent 骨架上做的二次开发。我保留了 Agent 划分，把编排改成确定性 Supervisor 和有限任务依赖；本地新增认证、订单/工单状态机、7 个类型化工具、审批和事务执行、BGE/pgvector 检索、React 工作台。本轮补了 48 条决策层 Benchmark、14 条端到端 Benchmark、Prompt 版本化、官方 MCP Server、ANN 实验和 Phoenix trace。AI 辅助了部分实现，但我能现场跑测试、解释取舍和失败；我不声称生产上线或从零原创。

## 6. 3 分钟口述结构

1. **问题**：售后客服要可追溯、可审批、不能编造；
2. **架构**：四角色 + 确定性调度 + 计划/执行权分离；
3. **RAG**：BGE/pgvector + 引用 + 权限前置过滤；
4. **评测**：48 条决策层 + 14 条端到端，两个数字不混用；
5. **失败**：多 Agent 没比单 Agent 更准、缺原因时模型替用户补；
6. **边界**：上游骨架、AI 辅助、无生产流量、训练未实操。

## 7. 面试官可能追问

| 追问 | 回答要点 |
|---|---|
| “哪些是你写的？” | 按贡献矩阵逐项说；上游 Agent 划分不算原创 |
| “AI 辅助到什么程度？” | 需求/取舍/验收由本人确认；实现有 AI 辅助；能现场改 |
| “92.4% 是什么？” | 决策层任务成功率，不是回答质量；端到端另有 89.3% |
| “为什么端到端不是 100%？” | 两个真实缺口：多轮写入意图、缺原因自动补全 |
| “训练做过吗？” | 目前没有；计划 QLoRA SFT + DPO，等 GPU，不伪造 |