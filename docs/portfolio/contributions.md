# 上游、改造范围与个人贡献边界

上游：[bcefghj/smart-cs-multi-agent](https://github.com/bcefghj/smart-cs-multi-agent)。

本地可核对的上游历史对象：`e045f0256d42db3c800662f60bd957d9c78374a4`；本地 Python 数据基础基线：`0b4851bed69683325bf18996dd493bb58905ac34`。后者是本地提交，不冒认为上游版本。

上游历史快照包含 Python/Go/Java 实现，以及四 Agent、Supervisor、示例记忆/工具、追踪和面试材料。**四 Agent 的划分与基本编排思想来自上游，不能记作个人原创。** 本项目按用户要求保留 Python 后端，并在其上增加 React 界面、业务闭环、评测和本轮补充模块。

## 1. 贡献矩阵

| 模块 | 来源 | 本地动作 | 证据 | 能否现场解释 |
|---|---|---|---|---|
| 四 Agent 划分、Supervisor 思想 | 上游 | 保留并改造成确定性有限调度 | `agents/supervisor.py`、[编排图](../agent-orchestration.md) | ✅ |
| 认证、会话、账号隔离 | 本地新增 | 实现/测试 | `services/auth.py`、`api/auth.py`、`tests/test_auth.py` | ✅ |
| 订单事实、工单状态机 | 本地新增 | 实现/测试 | `services/orders.py`、`services/tickets.py` | ✅ |
| 7 个类型化业务工具 | 本地新增 | 实现/测试 | `services/actions.py`、`schemas/actions.py` | ✅ |
| 动作/内容审查、审批、事务执行、幂等 | 本地新增 | 实现/测试 | `services/compliance.py`、`approvals.py`、`execution.py` | ✅ |
| 复合任务、持久化运行、SSE 续读 | 本地新增 | 实现/测试 | `services/tasks.py`、`persistence/`、`durable/` | ✅ |
| 原文件入库、BGE/pgvector、权限和版本过滤 | 本地新增 | 实现/实验 | `ingestion/`、`retrieval/`、`memory/bge_memory.py` | ✅ |
| 冻结候选、BM25/RRF、重排消融 | 本地新增 | 设计/执行/保留负结果 | `evaluation/`、`data/evaluation-agent-candidates-v2/` | ✅ |
| React 工作台、SSE 展示 | 本地新增 | 实现/测试 | `frontend/src/`、`frontend/e2e/` | ✅ |
| 容器、备份恢复、交付检查 | 本地新增 | 实现/验证 | `Dockerfile*`、`deploy/`、`delivery.py` | ✅ |
| 48 条决策层 Agent Benchmark + 3 次重复 | 本轮新增 | 设计/实现/跑数/写报告 | `data/agent-benchmark-v1/`、`src/smart_cs/benchmark/`、[报告](agent-benchmark.md) | ✅ |
| 14 条端到端 Benchmark | 本轮新增 | 设计/实现/跑数/写报告 | `data/agent-e2e-v1/`、`e2e_runner.py`、[报告](agent-e2e-benchmark.md) | ✅ |
| Prompt 注册表与 A/B | 本轮新增 | 设计/实现/跑数 | `prompts/`、`src/smart_cs/prompts/`、[报告](prompt-registry.md) | ✅ |
| 官方 MCP Server（3 只读工具） | 本轮新增 | 实现/Inspector 验证 | `src/smart_cs/mcp/`、[报告](mcp-server.md) | ✅ |
| 精确 vs HNSW 实验 | 本轮新增 | 设计/执行/负结果 | `scripts/evaluate_ann.py`、[报告](retrieval-ann.md) | ✅ |
| Phoenix trace、Docker 构建验证 | 本轮新增 | 接入/验证 | `scripts/demo_full_trace.py`、[可观测性](observability.md)、[部署](../deployment.md) | ✅ |
| QLoRA SFT / DPO | 尚未执行 | 计划中，等 GPU | [缺口方案](../interview/ai-intern-gap-closure-plan.md) | ❌ 未实操 |

## 2. AI 辅助边界

会话中使用了 AI 编程辅助。准确表述是：

- **需求、取舍、验收标准**由本人确认；
- 部分实现代码、测试和文档由 AI 辅助生成；
- 本人需要能逐项解释、运行、修改，并承担最终判断；
- 不把“AI 生成”说成“逐行独立手写”，也不把“能运行”说成“生产验证”。

面试时建议主动说：

> “这是在上游四 Agent 骨架上做的二次开发，AI 辅助了部分实现。我能现场打开任意模块、解释取舍、跑测试；我不声称从零原创整个系统。”

## 3. 不能声称的内容

- 不声称公司任职、团队规模、真实用户/流量、CSAT/FCR；
- 不声称生产准确率、真实支付、金融合规认证；
- 不声称独立从零原创整个系统；
- 不声称模型训练已实操（目前未做）；
- 不把上游仓库 URL 说成个人已发布作品；
- 不虚构 commit 数；当前工作树的改动以文件为准。

## 4. 现场可核对的命令

```powershell
# 新增评测
.\.venv\Scripts\python.exe scripts/build_agent_benchmark.py --check
.\.venv\Scripts\python.exe scripts/build_agent_e2e.py --check
.\.venv\Scripts\python.exe -m unittest tests.test_agent_benchmark tests.test_agent_e2e
.\.venv\Scripts\python.exe scripts/run_agent_e2e.py --mode fake

# MCP
.\.venv\Scripts\python.exe -m unittest tests.test_mcp_server

# Prompt 注册表
.\.venv\Scripts\python.exe -m unittest tests.test_prompt_registry

# 检索实验
.\.venv\Scripts\python.exe scripts/evaluate_ann.py --limit 48 --query-source chunks
```

## 5. 60 秒口述

> 这个项目是在上游四 Agent 骨架上做的二次开发。我保留了它的 Agent 划分，把编排改成确定性 Supervisor 和有限任务依赖；本地新增了认证、订单/工单状态机、7 个类型化工具、审批和事务执行、BGE/pgvector 检索、React 工作台。本轮我又补了 48 条决策层 Benchmark、14 条端到端 Benchmark、Prompt 版本化、官方 MCP Server、检索 ANN 实验和 Phoenix trace。AI 辅助了部分实现，但我能现场跑测试、解释取舍和失败；我不声称生产上线或从零原创。

## 6. 3 分钟口述结构

1. **问题**：客服售后需要可追溯、可审批、不能编造；
2. **架构**：四角色 + 确定性调度 + 计划/执行权分离；
3. **RAG**：BGE/pgvector + 引用 + 权限前置过滤；
4. **评测**：48 条决策层 + 14 条端到端，两个数字不混用；
5. **失败**：多 Agent 没有比单 Agent 更准、缺原因时模型会替用户补；
6. **边界**：上游骨架、AI 辅助、无生产流量、训练未实操。

---

*本页只描述可核对的工作范围，不推断用户逐行独立编写；面试前请按实际参与逐项确认。*