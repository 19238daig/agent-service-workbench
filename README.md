# SmartCS · 可审计的电商售后多智能体系统

> Aftercare Agent Workbench · 四类 Agent + 确定性 Supervisor + 服务端受控执行

面向电商售后场景的多 Agent 客服系统：把**政策问答、订单/工单查询、退款资格核验、工单办理、人工审批与办理回执**放进同一条可追溯、可恢复的链路。

[在线演示](http://101.132.94.33:18000/) · [评测结果](#评测结果) · [Agent 编排](docs/agent-orchestration.md) · [工程架构](docs/architecture.md) · [项目文档](docs/README.md)

> **在线体验**：打开 <http://101.132.94.33:18000/>，点击「一键体验演示账号」即可进入（自动生成 6 笔演示订单和 2 张示例工单，无需注册）。

![工作台 · 对话与 Agent 协作](docs/portfolio/current-ui-chat.png)

*当前版本界面（合成演示数据）：登录工作台、订单总览与运营总览如下*

| 登录工作台 | 订单总览 |
| --- | --- |
| ![登录工作台](docs/portfolio/current-ui-login.png) | ![订单总览](docs/portfolio/current-ui-orders.png) |

![运营总览](docs/portfolio/current-ui-overview.png)

## 30 秒了解

- **受控多 Agent 编排**：意图路由、知识检索、工单处理、合规审查四类 Agent 由确定性 Supervisor 调度；模型只输出结构化 `ActionPlan`，参数校验、权限控制、用户确认、独立审批、事务内事实复核与幂等回执全部由服务端掌握。
- **可审计 RAG**：权限、发布状态与失效版本在 SQL 排序前过滤；回答绑定逐字引用 + `chunk_id` 校验与语义支持性审查，证据不足时失败关闭。同条款切片合并将 16 条对照集 Top-5 完整证据命中由 12/16 提升至 16/16，切片数量减少 53.2%。
- **可量化评测**：48 条决策层任务 3 轮消融，决策成功率 74.3% → 92.4%，拦截召回率 36.4% → 97.0%；14 条端到端任务均值 89.3%，失败案例逐条保留。
- **四层记忆与恢复**：会话元数据、结构化档案、近期摘要、滑动窗口；PostgreSQL Checkpointer + 执行锁 + SSE 事件 ID 续读，取消/恢复为显式命令。
- **性能与工程交付**：权限/索引版本/模型配置感知的两级缓存，暖缓存检索 P95 679.7ms → 321.1ms（降低 52.8%）；24 次并发重试未重复建单；65 项 Playwright 浏览器回归、Docker Compose 部署与独立环境备份恢复演练。

## 这个项目解决什么问题

售后客服常见的问题不是“不会回答”，而是：

- 政策、订单、工单分散在不同系统，顾客要重复描述；
- 模型容易把“申请登记”说成“已经退款”，或者编造政策；
- 退款、改状态等写操作不能只靠一句“模型同意”；
- 出了问题要能查：这一轮用了哪个模型、哪版 Prompt、查了哪些资料、为什么停住；
- 评测不能只看“回答像不像”，还要看任务是否真的完成、该拦的是否拦住。

这个项目用四个模型角色 + 确定性调度 + 服务端授权，把上述问题落成可运行、可测试的工程实现。

## 能做什么

| 场景 | 用户怎么用 | 系统怎么处理 |
| --- | --- | --- |
| 查售后政策 | 「退款审核通过后多久到账？」 | BGE-M3 + pgvector 检索，回答绑定逐字引用；无依据时澄清或转人工 |
| 查订单/工单 | 「订单 ORDER-A-001 现在什么状态？」 | 先校验账号归属，再查数据库；只读查询不进入审批 |
| 申请退款 | 「为订单 ORDER-A-001 申请退款 100 元」 | 生成待确认草稿，经过合规审查、用户确认和必要审批后事务执行 |
| 转人工 | 「包裹破损了，请转人工」 | 工单附带问题摘要、已核实订单信息和待核实事项 |
| 查历史工单 | 「我上次那张工单怎么样了？」 | 从本人近期跨会话摘要定位，再读取最新状态 |
| 售后自助 | 找说明书、下载、确认已解决 | 按完整型号匹配公开版本，确认后更新工单 |

## 核心设计

### 1. 四个模型角色 + 确定性 Supervisor

- `intent_router`：意图、实体、任务提案；
- `knowledge_rag`：政策检索与引用回答；
- `ticket_handler`：订单/工单查询与业务草稿；
- `compliance_checker`：动作审查、出站内容审查、回执审查。

Supervisor、任务依赖、审批和事务执行**不是额外大模型**。系统最多 6 个任务、1 个写动作、8 步；模型只提出计划，执行权在服务端。

```mermaid
flowchart TD
    CHAT["客服对话"] --> MEMORY["主动记忆节点"]
    MEMORY -->|常规请求| INTENT["意图路由 Agent"]
    MEMORY -->|已核验结果| COMPLIANCE
    INTENT --> ROUTE["Supervisor 分派"]
    ROUTE -->|政策/资料| KNOWLEDGE["知识检索 Agent"]
    ROUTE -->|订单/工单/办理| TICKET["工单处理 Agent"]
    ROUTE -->|需澄清/直接审查| COMPLIANCE["合规审查 Agent"]
    KNOWLEDGE --> COMPLIANCE
    TICKET --> COMPLIANCE
    COMPLIANCE --> SUMMARY["Supervisor 汇总"]
    SUMMARY --> APPROVAL["用户确认 / 人工审批"]
    APPROVAL --> EXECUTE["事务执行 + 幂等回执"]
    EXECUTE --> REVIEW["结果复核"]
```

完整 15 节点 22 条边见 [Agent 编排](docs/agent-orchestration.md)。

### 2. 计划与执行权分离

模型只输出类型化 `ActionPlan`；服务端检查：

- 身份与资源归属；
- 参数、金额、版本和缺槽；
- 动作/出站合规审查；
- 用户确认与独立审批；
- 事务内事实版本复核；
- 动作 ID 幂等，提交后回复失败也保留真实结果。

### 3. RAG：可审计，而不是“检索到就回答”

默认链路：

1. PDF/HTML/Markdown 解析、版本化切片、原文件哈希；
2. 本地 **BGE-M3** 生成 1024 维向量，写入 **PostgreSQL + pgvector**；
3. 权限、发布状态、有效版本**在 SQL 排序前过滤**；
4. 精确余弦召回（可选 BM25/RRF），再用 **bge-reranker-v2-m3** 重排；
5. 模型输出 `claim + chunk_id + 逐字 quote`；
6. 服务端校验 quote 是原文子串、授权/版本未变；
7. 第二阶段支持性审查；失败关闭，返回 `no_evidence / insufficient / conflict / not_current / unsupported_claim`。

最终引用编号和来源由服务端渲染，模型不能自己编 URL 或引用。

**LlamaIndex 可选后端**：`RAG_BACKEND=llamaindex` 时，用 `VectorStoreIndex` + `SimpleVectorStore` 复用现有 chunk/向量做检索，权限过滤仍用 `kb_document_id`，引用/支持审查仍走自研链路。48 条检索 Recall@10 100%，6 条 RAG E2E 6/6；默认仍是 `custom`。详见 [LlamaIndex 报告](docs/portfolio/llamaindex-rag.md)。

### 4. 记忆与恢复

- 四层记忆：会话元数据、结构化档案、近期摘要、滑动窗口；
- 档案有版本、来源、生效时间；`valid_on` / `known_at` 可回看历史；
- PostgreSQL Checkpointer + 执行锁；SSE 按事件 ID 续读；
- 取消、恢复是显式命令，读取历史不会重复调用模型。

## 评测结果

数字来自可复现的冻结评测、报告与测试输出，保留分母与失败案例。

| 评测 | 结果 | 说明 |
| --- | --- | --- |
| 48 条决策层 Agent Benchmark | **92.4%**（3 次均值，89.6–95.8） | 路由/工具/参数/缺槽/拦截 |
| 同一 Benchmark：去掉服务端守卫 | **74.3%** | raw 配置，拦截召回仅 36.4% |
| 同一 Benchmark：单控制器 | **44.4%** | 路由 56.9%，6–8 次格式错误 |
| 14 条端到端 Benchmark | **89.3%**（2 次均值） | workflow 81.3%，RAG 100%，未支持放行 0 |
| LlamaIndex 并行后端 | 48 条 Recall@5/10 **100%**；6 条 RAG E2E **6/6** | 默认不启用 |
| 检索精确 vs HNSW | 616 向量下 Recall@10 100%，p95 无显著收益 | 继续用精确余弦 |
| RAG 证据覆盖与切片优化 | **16/16** Top-5 完整证据命中（12/16 → 16/16） | 同条款切片合并，切片数量 **−53.2%** |
| 检索缓存（暖缓存） | P95 **679.7ms → 321.1ms**（−52.8%） | 权限/索引版本/模型配置感知两级缓存 |

证据：

- [决策层 Benchmark](docs/portfolio/agent-benchmark.md) · [重复证据](docs/portfolio/agent-benchmark-repeat.json)
- [端到端 Benchmark](docs/portfolio/agent-e2e-benchmark.md) · [证据](docs/portfolio/agent-e2e-summary.json)
- [LlamaIndex 报告](docs/portfolio/llamaindex-rag.md) · [证据](docs/portfolio/llamaindex-summary.json)
- [检索实验](docs/portfolio/retrieval-ann.md) · [可观测性](docs/portfolio/observability.md)

## 工程证据

- 前端 `npm run build` + **65 项 Playwright 浏览器回归**通过；后端模块测试、PostgreSQL 契约验证与冻结评测 manifest 校验通过；
- **48+14** 条冻结评测任务，保留分母与失败案例；
- **Prompt 注册表**：6 个 Prompt 有版本、内容哈希和 A/B；
- **MCP Server**：官方 SDK、stdio、3 个只读工具，Inspector 验证；
- **Phoenix trace**：意图 → 工单 → 合规 → 汇总 → 审批门；
- **Docker**：主镜像 + Worker 镜像构建验证，镜像内 Prompt 可加载。

界面与协作过程见上方「对话与 Agent 协作」；更多演示与复现方式见 [演示与复现](docs/portfolio/demo-runbook.md)。

## 技术栈

| 层 | 技术 |
| --- | --- |
| 前端 | React 19、TypeScript strict、Vite、Recharts、react-resizable-panels、Lucide、Anime.js |
| 后端 | Python 3.12、FastAPI、Pydantic、SQLAlchemy async |
| Agent | LangGraph、LangChain Core |
| 数据 | PostgreSQL、pgvector、Redis、Celery |
| RAG | BGE-M3、bge-reranker-v2-m3（本地或 OpenAI 兼容远端 API）、pgvector、BM25/RRF、LlamaIndex（可选） |
| 观测 | OpenTelemetry、Phoenix |
| 交付 | Docker Compose、Playwright、unittest |

## 本地启动

### 1. 前置

- Python 3.12；
- Node.js 24；
- Docker Desktop（PostgreSQL、Redis）。

### 2. 安装

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.lock.txt
.\.venv\Scripts\python.exe -m pip install -e . --no-deps
if (-not (Test-Path -LiteralPath '.env')) { Copy-Item .env.example .env }
```

在 `.env` 中填写 `OPENAI_API_KEY`、`OPENAI_BASE_URL`、`MODEL_NAME`。各角色可用 `INTENT_/KNOWLEDGE_/TICKET_/COMPLIANCE_` 前缀单独配置。

### 3. 初始化

```powershell
.\.venv\Scripts\python.exe -m smart_cs.foundation configure
docker compose -p smart-cs-foundation up -d --wait postgres redis
.\.venv\Scripts\python.exe -m smart_cs.delivery init
Push-Location frontend
npm ci
npm run build
Pop-Location
.\.venv\Scripts\python.exe scripts/manage_accounts.py bootstrap
```

### 4. 启动

```powershell
.\.venv\Scripts\python.exe -m smart_cs.delivery serve
```

打开 `http://127.0.0.1:8000/`，用 bootstrap 输出的账号登录。接口文档：`http://127.0.0.1:8000/docs`。

### 5. 启用真实 RAG

```powershell
.\.venv\Scripts\python.exe -m smart_cs.rag_cli start-models
.\.venv\Scripts\python.exe -m smart_cs.rag_cli index --activate
```

`RAG_ENABLED=true`、`RAG_BACKEND=custom`（默认）或 `llamaindex`（需安装 `requirements-llamaindex.txt`）。

## Docker

```powershell
docker build -t smart-cs-local .
docker build -f Dockerfile.worker -t smart-cs-worker .
docker compose up -d
```

主镜像包含已构建前端；本地开发也可以只用 `start.py`。

## 目录

```text
src/smart_cs/agents/       四角色与 Supervisor
src/smart_cs/services/     订单/工单/审批/执行/合规
src/smart_cs/retrieval/    BGE/pgvector、混合检索、重排、引用、LlamaIndex 后端
src/smart_cs/ingestion/    PDF/HTML 解析、切片、版本化入库
src/smart_cs/benchmark/    决策层 + 端到端 + LlamaIndex 评测
src/smart_cs/mcp/          官方 MCP 只读服务
prompts/                  版本化 Prompt
frontend/src/             客服工作台
data/agent-*/             冻结评测集（小样本）
docs/                     架构、评测、面试与实施记录
tests/                    后端契约与回归
```

## 测试

```powershell
# 后端
.\.venv\Scripts\python.exe -m unittest discover -s tests -p "test_*.py"

# 新增模块
.\.venv\Scripts\python.exe -m unittest tests.test_agent_benchmark tests.test_agent_e2e tests.test_prompt_registry tests.test_mcp_server tests.test_llamaindex_backend

# 前端
cd frontend
npm run build
npm run test:e2e
```

评测复现：

```powershell
.\.venv\Scripts\python.exe scripts/run_agent_benchmark.py --mode fake --config current --limit 8
.\.venv\Scripts\python.exe scripts/run_agent_e2e.py --mode fake
.\.venv\Scripts\python.exe scripts/evaluate_llamaindex.py --mode both --limit 48
```

## 文档导航

| 想找什么 | 文档 |
| --- | --- |
| 业务范围、架构、代码走读 | [业务范围](docs/business-scope.md) · [工程架构](docs/architecture.md) · [代码导读](docs/code-walkthrough.md) |
| Agent 编排、记忆、模型 | [编排](docs/agent-orchestration.md) · [记忆](docs/agent-memory.md) · [模型配置](docs/agent-models.md) |
| 评测与实验 | [决策 Benchmark](docs/portfolio/agent-benchmark.md) · [端到端](docs/portfolio/agent-e2e-benchmark.md) · [LlamaIndex](docs/portfolio/llamaindex-rag.md) |
| Prompt / MCP / 观测 | [Prompt 注册表](docs/portfolio/prompt-registry.md) · [MCP](docs/portfolio/mcp-server.md) · [Phoenix](docs/portfolio/observability.md) |
| 面试材料 | [JD 调研](docs/interview/ai-intern-jd-survey.md) · [契合度审查](docs/interview/project-jd-fit-review.md) · [贡献边界](docs/interview/contribution-evidence.md) |

## 许可

本项目采用 MIT LICENSE（见 [LICENSE](LICENSE)）。第三方依赖与公开资料各自保留其来源与许可；仓库不包含本地 `.env`、私有数据库或原始附件。

---

如果这个项目对你有帮助，欢迎从 [文档索引](docs/README.md) 开始阅读；评测和失败案例都在 `docs/portfolio/` 下，可以按报告复现。
