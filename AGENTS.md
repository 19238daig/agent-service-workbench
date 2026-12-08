# AGENTS.md

本文件面向在本仓库中工作的 AI Agent 和开发者。目标是**优先遵循现有架构、保持可审计性、不要把本地演示包装成生产系统**。

---

## 1. 项目定位与硬约束

- 项目是**本地演示型**电商售后多 Agent 系统，不是生产客服平台。
- 四个模型角色：`intent_router`、`knowledge_rag`、`ticket_handler`、`compliance_checker`；Supervisor、任务调度、审批、事务执行是**确定性服务，不是额外大模型**。
- 核心原则：**模型只提出计划，服务端掌握执行权**。不要绕过授权、用户确认、独立审批、事务内事实复核和幂等回执。
- 不要为了“更像 Agent”而增加 Agent 数量、放开写操作或让 LLM 自由规划全局任务。
- 默认 RAG 后端是自研 `custom` 链路；LlamaIndex/MCP/vLLM 等属于可选模块，不要擅自改为默认。

## 2. 技术栈（以配置为准）

| 层 | 技术 |
| --- | --- |
| 后端 | Python 3.12、FastAPI、Pydantic v2、SQLAlchemy 2 async |
| Agent | LangGraph、LangChain Core / langchain-openai |
| 数据库 | PostgreSQL + pgvector；Alembic 迁移；SQLite 仅测试/离线适配 |
| 异步任务 | Redis、Celery |
| RAG | 本地 BGE-M3、bge-reranker-v2-m3、pgvector、BM25/RRF；LlamaIndex 可选 |
| 前端 | React 19、TypeScript strict、Vite；Playwright E2E |
| 观测 | OpenTelemetry；Phoenix 为本地可选 |
| 交付 | Docker Compose、Dockerfile / Dockerfile.worker |

依赖来源：

- 主依赖：`requirements.txt`，锁定版本：`requirements.lock.txt`；
- Worker：`requirements.worker.txt`、`Dockerfile.worker`；
- 可选：`requirements-mcp.txt`、`requirements-llamaindex.txt`、`requirements-observability.txt`、`requirements-rag-worker.txt`、`requirements-training.txt`。
- **不要引入新的 Web/Agent/ORM/前端框架**，除非任务明确要求且先说明迁移与回滚方案。

## 3. 目录与职责

```text
src/smart_cs/agents/       四角色、Supervisor、计划组件
src/smart_cs/api/          FastAPI 路由、认证、SSE、错误处理
src/smart_cs/services/     业务编排、动作授权、审批、事务执行、合规
src/smart_cs/repositories/ 只读/受控数据库访问
src/smart_cs/db/           SQLAlchemy 模型、Database、seed
src/smart_cs/schemas/      Pydantic 请求/响应/领域契约
src/smart_cs/retrieval/    BGE/pgvector、混合检索、重排、引用、LlamaIndex 适配
src/smart_cs/ingestion/    PDF/HTML/Markdown 解析、切片、版本化入库
src/smart_cs/memory/       四层记忆与账本
src/smart_cs/persistence/  会话、运行、PostgreSQL Checkpointer
src/smart_cs/durable/      持久化执行、事件、恢复
src/smart_cs/background/   Celery Worker、任务
src/smart_cs/evaluation/   冻结评测、指标、消融
src/smart_cs/benchmark/    决策层 / 端到端 Benchmark
src/smart_cs/mcp/          官方 MCP 只读服务
src/smart_cs/prompts/      Prompt 注册表
src/smart_cs/semantic/     业务语义目录与 resolver
src/smart_cs/observability/ 运行观测、模型调用、工具记录
src/smart_cs/performance/  缓存、预算、改写策略
frontend/src/              React 工作台
tests/                     后端 unittest
migrations/versions/       Alembic 迁移 0001–0019
prompts/                   版本化 Prompt YAML
data/                      冻结评测集与本地资料（大文件/原件不进 Git）
scripts/                   运维、评测、验证脚本
docs/                      架构、评测、作品集、面试与实施记录
```

**分层规则**：`api → services → repositories → db`；Agent 不应直接写业务库。写操作统一走类型化工具、审批和事务执行。

## 4. 代码规范与命名

### Python

- 使用 Python 3.12；新文件优先使用 `from __future__ import annotations` 和类型标注。
- 命名：模块/函数/变量 `snake_case`，类 `PascalCase`，常量 `UPPER_SNAKE_CASE`。
- 所有 I/O 用 `async`/`await`；不要在请求路径中做同步数据库或长阻塞调用。
- 外部输入用 Pydantic 模型校验；API 输入模型通常 `ConfigDict(extra='forbid')`。
- 业务错误用 `ApplicationError` / `fail(...)`，由统一错误处理生成 `ErrorResponse`；不要直接返回原始供应商错误或堆栈。
- Agent Prompt 不在代码里内联新增；放到 `prompts/<role>/<name>/vN.yaml`，通过 `smart_cs.prompts` 读取。
- 金额用 `Decimal`/两位小数字符串；时间用 timezone-aware UTC；资源 ID 保持字符串类型，不自行改格式。
- 仓库现有代码风格偏紧凑，且**没有配置 black/ruff/mypy**。不要对未修改文件做大规模格式化；跟随相邻代码风格即可。

### 前端

- TypeScript `strict`；函数组件 + hooks；不引入新的状态管理库。
- 样式集中在 `src/styles.css`、`theme.css`、`workbench.css`、`product/product.css` 等现有文件，使用现有 CSS 变量/令牌。
- API 调用统一走 `src/auth.ts` 的 `apiFetch` 和 `src/product/api.ts` 的 `request`/`DeskError`；不要绕过认证头。
- 交互元素保留现有 `aria-label`/`role`；工作流节点保留 `data-node`/`data-status` 约定，Playwright 依赖它们。
- 前端构建产物 `frontend/dist` 由 FastAPI 提供；不要把 `node_modules`、`dist` 提交入库。

### 测试

- 后端使用 `unittest`，文件名 `test_*.py`；异步用例用 `IsolatedAsyncioTestCase`。
- 单元/契约测试使用临时 SQLite 或 `AUTH_VERIFY_SCHEMA` 隔离 PostgreSQL schema；不要在测试中访问真实业务库。
- 模型调用测试使用 `FakeListChatModel` 或脚本化模型；不要依赖真实 API Key。
- 评测数据必须走冻结 manifest/哈希；不要修改标签来“让测试通过”。

## 5. 数据库与迁移

- 结构变更必须新增 Alembic 迁移（`migrations/versions/` 递增编号）；**不要修改已应用的迁移**。
- 迁移后运行 `python -m alembic upgrade head` 和 `python -m alembic check`。
- 业务查询放在 `repositories/`，并且必须带 owner/权限条件；不要在 API 层拼 SQL。
- 写操作使用事务；审批、执行、回执、事件要保持原子性和幂等。
- 金额、版本、时间字段遵循现有列类型；不要用浮点数替代 `Decimal`。
- 只有离线/测试适配可以使用 SQLite；真实向量检索要求 PostgreSQL + pgvector。

## 6. API 规范

- 路由统一挂在 `/api/...`；新增路由在 `src/smart_cs/api/main.py` 注册。
- 请求/响应使用 `schemas/` 中的 Pydantic 模型；错误统一为：
  `{"detail": "...", "error": {"code", "message", "request_id", "trace_id", "run_id", "fields"}}`。
- 身份来自 Bearer token / 服务端会话，**不要信任请求体里的 `user_id`**。
- 登录/刷新使用 HttpOnly refresh cookie + CSRF；刷新/登出需做 Origin 校验。
- 写请求需要 `client_request_id` 时，必须保留幂等语义；不要生成新的 ID 重试已确认的办理。
- SSE 事件使用持久化事件 ID；`Last-Event-ID` 与 `after` 冲突时返回明确错误。
- 响应头 `Cache-Control: no-store` 用于认证和运行事件；不要在 API 响应/日志中泄露 Prompt 全文、密钥、PII 或未审查草稿。

## 7. RAG 与评测约定

- 默认链路：权限/版本过滤 **在 SQL 排序前**；精确 pgvector 余弦；可选 BM25/RRF；bge-reranker 重排。
- 引用必须绑定 `chunk_id` + 逐字 quote + 文档版本/定位；无依据时失败关闭，不允许“先回答再补引用”。
- 默认 `RAG_RETRIEVAL_MODE=dense`、`RAG_BACKEND=custom`。不要为了实验把 hybrid/ANN/LlamaIndex 设为默认。
- LlamaIndex 仅作为并行适配器：`RAG_BACKEND=llamaindex`，内存 `SimpleVectorStore` 复用现有向量；不要在主 venv 安装 `llama-index-vector-stores-postgres`（会降级 SQLAlchemy/asyncpg）。
- 评测分为决策层（48 条）和端到端（14 条），数字不能混用；报告必须保留分母、失败案例和“非人工金标”说明。
- 新增/修改评测 case 必须生成新版本或更新 manifest 哈希；不要改写已冻结的 test split。

## 8. 修改、测试与验证

标准顺序：

1. 先读相关模块、现有测试和文档，确认改动落在哪一层；
2. 小步修改，保持默认行为和错误语义；
3. 补测试（正常、拒绝、越权、恢复/幂等至少覆盖受影响路径）；
4. 跑相关测试，再跑更广的回归；
5. 更新对应文档/证据；不要只改代码不改说明。

常用命令：

```powershell
# 后端全量
.\.venv\Scripts\python.exe -m unittest discover -s tests -p "test_*.py"

# 隔离模块（推荐，避免测试间污染）
.\.venv\Scripts\python.exe scripts/check_backend.py --isolated-modules

# 数据库
.\.venv\Scripts\python.exe -m alembic upgrade head
.\.venv\Scripts\python.exe -m alembic check

# 前端
cd frontend
npm run build
npm run test:e2e

# 评测
.\.venv\Scripts\python.exe scripts/run_agent_benchmark.py --mode fake --config current --limit 8
.\.venv\Scripts\python.exe scripts/run_agent_e2e.py --mode fake
.\.venv\Scripts\python.exe scripts/evaluate_llamaindex.py --mode both --limit 48
```

注意：

- `scripts/check_backend.py` 会校验冻结数据 manifest；`data/` 不完整时先恢复数据，不要跳过校验。
- 需要真实 PostgreSQL/Redis 的测试可能在本机跳过；不要把“跳过”当成“通过”。
- 真实模型联调会产生费用；优先 fake/脚本化模型，明确标注 live 结果。
- 不声称远程 GitHub Actions 已执行；仓库有 CI 配置，但以实际运行记录为准。

## 9. 敏感配置与禁止擅自修改

**绝对不要提交或打印：**

- `.env`、`.env.local`、任何真实 API Key/密码；
- `.local/`（运行产物、私有报告、数据库、备份、账号文件）；
- `data/knowledge-imports/blobs/`、`data/public-after-sales-*/sources/` 等原始附件；
- `*.db`、`*.sqlite3`、`*.dump`、`*.backup`、日志。

**未经明确要求不要改：**

- 已应用迁移、冻结评测 manifest/cases/labels、test split；
- `prompts/*/v1.yaml`（v1 要求字节稳定；要改 Prompt 请新增 `v2.yaml` 并通过注册表切换）；
- 默认 `RAG_BACKEND=custom`、默认 dense 检索、审批/授权/认证的 fail-closed 逻辑；
- `requirements.lock.txt` 的主依赖版本；不要为 LlamaIndex 降级 SQLAlchemy/asyncpg；
- 上游 LICENSE/版权、贡献边界文档中的“非原创/非生产”声明；
- `.env.example` 中的占位符可以补说明，但不要写入真实凭据。

## 10. 待确认（不要自行编造）

以下信息在仓库中没有明确统一约定，改动前应先确认：

- Python 格式化/lint/类型检查工具与行宽（当前无 black/ruff/mypy 配置）；
- 测试覆盖率门槛、分支保护规则；
- 生产部署目标、域名、TLS/反向代理方案；
- 外部公开资料的再分发许可边界；
- 是否以及何时执行 QLoRA/DPO 训练实验（当前未执行，GPU 资源待定）；
- LlamaIndex 是否最终替换默认后端（当前仅并行实验）。

## 11. 完成定义

一个改动算完成，至少满足：

- 代码在正确层级，默认行为未被无意改变；
- 有对应测试，相关回归通过；
- 数据库变更走迁移并通过 `alembic check`；
- API/错误/权限语义与现有约定一致；
- 文档、评测证据或限制说明已同步；
- 没有提交密钥、`.local` 数据或未脱敏的业务数据；
- 不把本地演示、候选标签或单次实验写成生产结论。

---

*本文件基于当前仓库代码与配置整理；未确认项已标注。修改本文件不需要改动其他项目文件。*