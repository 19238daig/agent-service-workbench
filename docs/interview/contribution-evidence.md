# 项目能力与面试核对清单

> 配套：[项目范围与贡献说明](../portfolio/contributions.md)
> 用法：面试前逐项打开、运行、口述；不能只背结论。

## 1. 十个能现场打开并解释的文件

| # | 文件 | 要讲清什么 |
|---|---|---|
| 1 | `src/smart_cs/agents/supervisor.py` | 为什么用确定性 Supervisor，而不是让 LLM 自由规划 |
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

1. **多 Agent 完成率没有高于单 Agent**：旧 12 条对照 A1 10/12、当前多 Agent 6/12；48 条 Benchmark 里 single 44.4%，current 92.4%，但这是“单控制器 vs 多角色+守卫”的组合差异，不能单独归因。
2. **缺原因时模型会替用户补**：端到端 `e2e-refund-missing-reason` 第二次运行直接生成草稿并进入审批；决策层同名 case 也出现过。
3. **多轮补槽时写入意图不延续**：`e2e-multi-turn-refund` 第二轮只说“ORDER-A-1001，退 100 元”，系统没有生成草稿。

## 4. 工程取舍

- 推理侧为主体，模型训练（QLoRA / DPO）列为后续计划，等待 GPU 资源；
- 工单登记与资金退款解耦，办理类动作需用户确认与独立审批，系统只登记申请，不接通实际支付；
- 前端 Playwright 用例使用受控 API 响应保证稳定回归，另有真实后端验收脚本与部署演练。

## 5. 60 秒口述

> SmartCS 是我面向电商售后场景设计实现的多智能体客服系统。基于 LangGraph 编排意图路由、知识检索、工单处理与合规审查四类 Agent，采用确定性 Supervisor 调度；模型只输出结构化 ActionPlan，参数校验、权限控制、用户确认、独立审批和事务执行都由服务端受控完成。RAG 在检索排序前过滤权限与版本，回答绑定逐字引用和 chunk_id 校验，证据不足时失败关闭。我还做了四层记忆、48 条决策层与 14 条端到端评测、Prompt 版本注册表、MCP 只读服务、检索缓存优化和 React 工作台。

## 6. 3 分钟口述结构

1. **问题**：售后客服要可追溯、可审批、不能编造；
2. **架构**：四角色 + 确定性调度 + 计划/执行权分离；
3. **RAG**：BGE/pgvector + 引用 + 权限前置过滤；
4. **记忆与语义**：四层记忆 + 7 类业务概念 + 工具调用契约；
5. **评测**：48 条决策层 + 14 条端到端，两个数字不混用；
6. **失败与边界**：多 Agent 没比单 Agent 更准、缺原因时模型替用户补；无生产流量、训练未实操。

## 7. 面试官可能追问

| 追问 | 回答要点 |
|---|---|
| “核心模块怎么组织？” | 按能力矩阵逐项讲：Agent 编排、受控执行、RAG、记忆、评测、前端与部署 |
| “92.4% 是什么？” | 决策层任务成功率，不是回答质量；端到端另有 89.3% |
| “为什么端到端不是 100%？” | 两个真实缺口：多轮写入意图、缺原因自动补全 |
| “训练做过吗？” | 目前没有；计划 QLoRA SFT + DPO，等 GPU，不伪造 |
