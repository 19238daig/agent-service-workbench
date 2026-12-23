# 项目范围与贡献说明

SmartCS 是面向电商售后场景的多智能体客服系统：基于 LangGraph 编排四类 Agent，采用模型规划、服务端受控执行的架构，覆盖政策问答、订单查询、退款资格核验、工单办理与人工审批。本页列出主要实现模块、可核对证据与现场复现入口。

## 1. 能力矩阵

| 模块 | 实现内容 | 证据 | 能否现场解释 |
|---|---|---|---|
| Agent 编排 | 意图路由、知识检索、工单处理、合规审查四类 Agent；确定性 Supervisor 与有限任务依赖调度；缺槽继续、人工确认与 PostgreSQL 检查点恢复 | `agents/supervisor.py`、[编排说明](../agent-orchestration.md) | ✅ |
| 认证与会话隔离 | 注册/登录、JWT 刷新、HttpOnly Cookie + CSRF、账号数据隔离 | `services/auth.py`、`api/auth.py`、`tests/test_auth.py` | ✅ |
| 订单与工单 | 订单事实查询、退款资格核验、工单状态机、分派与处理记录 | `services/orders.py`、`services/tickets.py`、`tests/test_orders.py`、`tests/test_tickets.py` | ✅ |
| 受控工具与办理 | 7 个类型化业务工具、参数校验与权限控制、用户确认、独立审批、事务内事实复核与幂等回执 | `services/actions.py`、`services/approvals.py`、`services/execution.py`、`tests/test_approvals.py` | ✅ |
| 复合任务与持久化运行 | 有限任务依赖、缺槽继续、PostgreSQL 检查点、SSE 增量进度与断线续读 | `services/tasks.py`、`persistence/`、`durable/`、`tests/test_durable_runs.py` | ✅ |
| 可审计 RAG | PDF/HTML/Markdown 解析入库、版本与权限过滤前置、BGE-M3/pgvector 精确余弦检索、BM25/RRF、bge-reranker-v2-m3 重排、逐字引用与 chunk_id 校验、语义支持性审查失败关闭 | `ingestion/`、`retrieval/`、`tests/test_grounded_answers.py` | ✅ |
| 记忆与业务语义 | 会话元数据、结构化档案、近期摘要、滑动窗口四层记忆；主动召回与跨会话任务衔接；7 类业务概念语义目录与工具参数约束 | `memory/`、`semantic/`、[记忆说明](../agent-memory.md) | ✅ |
| 评测与 Prompt 工程 | 48 条决策层 + 14 条端到端冻结评测集；3 轮消融与失败案例；6 个 Prompt 的注册表、SHA-256 内容哈希、版本切换与 A/B 追溯 | `evaluation/`、`benchmark/`、`data/agent-benchmark-v1/`、`data/agent-e2e-v1/`、`prompts/` | ✅ |
| React 工作台 | 对话与流式回复、引用核对、工单/订单/知识/运营/观测页面、可拖拽 Agent 协作分栏、Recharts 图表、记忆与偏好页面、Playwright E2E | `frontend/src/`、`frontend/e2e/` | ✅ |
| 观测与交付 | OpenTelemetry 链路、Phoenix trace、Docker Compose 交付、备份与恢复演练 | `scripts/demo_full_trace.py`、`Dockerfile*`、`deploy/`、`delivery.py` | ✅ |
| 检索实验 | 精确检索 vs HNSW 实验（616 向量下无显著收益）；同条款切片合并策略（Top-5 完整证据命中 12/16→16/16，切片数 −53.2%） | `scripts/evaluate_ann.py`、[实验报告](retrieval-ann.md) | ✅ |
| MCP 只读服务 | 官方 MCP SDK、stdio、3 个只读工具 | `src/smart_cs/mcp/`、[报告](mcp-server.md)、`tests/test_mcp_server.py` | ✅ |
| 模型训练 | QLoRA SFT / DPO 尚未执行（计划中，等 GPU） | [缺口方案](../interview/ai-intern-gap-closure-plan.md) | ❌ 未实操 |

## 2. 验证与复现命令

```powershell
# 决策层 / 端到端评测
.\.venv\Scripts\python.exe scripts/build_agent_benchmark.py --check
.\.venv\Scripts\python.exe scripts/build_agent_e2e.py --check
.\.venv\Scripts\python.exe scripts/run_agent_benchmark.py --mode fake --config current --limit 8
.\.venv\Scripts\python.exe scripts/run_agent_e2e.py --mode fake

# 后端模块
.\.venv\Scripts\python.exe -m unittest tests.test_agent_benchmark tests.test_agent_e2e
.\.venv\Scripts\python.exe -m unittest tests.test_mcp_server tests.test_prompt_registry

# 检索实验
.\.venv\Scripts\python.exe scripts/evaluate_ann.py --limit 48 --query-source chunks

# 前端构建与浏览器回归
cd frontend
npm run build
npm run test:e2e
```

## 3. 工程实践与验证

- **在线演示**：<http://101.132.94.33:18000/>，Docker Compose 部署，含健康检查、独立环境备份与恢复演练。
- **自动化验证**：前端 `npm run build` + 65 项 Playwright 用例；后端模块测试、冻结评测 manifest 哈希校验与 PostgreSQL 契约验证。
- **安全与可审计**：权限/版本过滤前置、逐字引用 + chunk_id 校验、服务端受控执行、用户确认与独立审批、事务内事实复核、幂等回执、SSE 事件持久化续读。
- **产品语义**：工单登记与资金退款解耦，办理类操作先确认后执行，系统只登记申请，不接通实际支付。
- **评测口径**：冻结评测集与 Prompt 均带版本哈希，保留分母与失败案例；指标为工程观测值。
- **训练计划**：QLoRA SFT / DPO 列为后续实验，等待 GPU 资源。

## 4. 60 秒口述

> SmartCS 是我面向电商售后场景设计实现的多智能体客服系统。基于 LangGraph 编排意图路由、知识检索、工单处理与合规审查四类 Agent，采用确定性 Supervisor 调度，模型只输出结构化 ActionPlan，参数校验、权限控制、确认审批和事务执行都由服务端受控完成。RAG 侧在检索排序前过滤权限和版本，回答绑定逐字引用与 chunk_id 校验，证据不足时失败关闭。我还补了四层记忆、48 条决策层与 14 条端到端评测、Prompt 版本注册表、MCP 只读服务、检索缓存优化和 React 工作台，所有数字都能在仓库里核对和复现。

## 5. 3 分钟口述结构

1. **问题**：售后客服需要可追溯、可审批、不能编造；
2. **架构**：四角色 + 确定性 Supervisor + 计划与执行权分离；
3. **RAG**：BGE-M3 / pgvector / Reranker + 逐字引用 + 权限前置过滤；
4. **记忆与语义**：四层记忆 + 7 类业务概念 + 工具调用契约；
5. **评测**：48 条决策层 + 14 条端到端，两个数字不混用；
6. **失败与边界**：保留负结果；演示项目、无生产流量、训练未实操。

---

*证据数字以仓库内评测报告、冻结 manifest 与测试结果为准；面试前请按实际可运行环境复核。*
