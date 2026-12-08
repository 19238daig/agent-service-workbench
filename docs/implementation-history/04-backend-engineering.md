# 第四步：工程边界、调用记录与最小检查流水线

验收日期：2026-11-14。对应路线图第 04 步。

本步建立可继续演进的 Schema、Service、Repository 边界，并让一次聊天请求关联到实际模型调用、耗时、供应商用量和持久化记录。现有聊天、SSE、四 Agent 分支、知识引用与数据库工单接口保持可用。GitHub Actions 配置已写入，本机对应检查已通过；没有向远端仓库推送或声称远端 CI 已运行。

## 代码边界

```mermaid
flowchart LR
  A[FastAPI / ASGI] --> B[ChatRequest / IdentityContext]
  B --> C[ChatService]
  C --> D[现有 LangGraph 四 Agent]
  D --> E[模型调用观测适配器]
  E --> F[供应商返回的 usage]
  C --> G[RunRepository]
  G --> H[PostgreSQL 运行与调用记录]
  H --> I[GET /api/runs/id]
```

| 目录/文件 | 责任 |
| --- | --- |
| `schemas/chat.py` | 聊天请求/响应，保留原有字段并增加关联标识 |
| `schemas/identity.py` | 不可变本地工作区上下文，明确 `authenticated=false` |
| `schemas/errors.py` | 稳定错误码、统一错误响应、异常分类 |
| `schemas/observability.py` | 运行、模型调用与可空 Token 用量契约 |
| `services/chat.py` | 一次执行、事件投影、历史写入和记录生命周期，与 HTTP 编码分离 |
| `services/identity.py` | 创建本地工作区上下文，不从客户端取得已认证角色 |
| `repositories/runs.py` | 仓储接口、数据库适配器及离线内存适配器 |
| `observability/context.py` | 请求和运行 ContextVar、用量汇总规则 |
| `observability/models.py` | 真实聊天模型调用、本地向量/重排调用的安全观测 |
| `api/observability.py` | 纯 ASGI 关联中间件与异常处理器，覆盖 SSE 全生命周期 |
| `migrations/versions/0003_run_observability.py` | `execution_runs`、`model_call_records` 两张增量表 |

当前按模块逐步建立边界，没有一次移动全部历史业务代码；已有工单仓储仍在 `db/tickets.py`，工具 ActionPlan、正式认证和完整业务服务按后续步骤实施。

## 关联与查询

每个 HTTP 请求生成服务端 `request_id` 与 `trace_id`，不采信客户端伪造的相同请求头。接受执行的聊天再生成独立 `run_id`。已初始化 OpenTelemetry 时，`trace_id` 使用实际根 Span 的 Trace ID；无 SDK/离线测试时仍有独立关联 ID。

- 响应头：`X-Request-ID`、`X-Trace-ID`；已准备聊天运行时还有 `X-Run-ID`。
- JSON 聊天响应：增加 `request_id`、`trace_id`、`run_id`、`recording_status`。
- SSE：首个 session、节点进度、complete/error 事件使用同一组 ID，兼容既有事件类型。
- 图状态与执行元数据：传递同一身份上下文和关联 ID。
- 查询：`GET /api/runs/{run_id}?user_id=当前本地工作区`。

数据库版本的记录在服务重启后可查。查询按声明的工作区过滤，其他工作区与未知运行均返回 404。这个过滤**不构成登录认证**：`user_id` 仍是客户端可声明的工作区 ID，不能将这个接口直接公开部署。`APP_MODE` 非 `local_demo` 时相关入口拒绝服务。认证与资源归属的可信主体将在第 07 步完成。

记录包含关联 ID、工作区 ID、运行状态、节点安全摘要、模型别名、操作名、调用耗时、Span ID、用量状态及错误码。不保存消息正文、系统提示词、未审查回答、模型密钥、供应商 URL 或原始错误响应。记录中的工作区 ID 和工单编号仍属于应按环境权限保护的运行元数据。

## usage 与耗时

优先读取 LangChain 返回消息的 `usage_metadata`，缺少时读取响应元数据的 `token_usage`/`usage`。只采信供应商实际返回的非负整数，不按字符长度估算 Token。

```json
{
  "input_tokens": null,
  "output_tokens": null,
  "total_tokens": null,
  "status": "unknown",
  "source": "missing"
}
```

字段部分存在时为 `partial`；全部存在时为 `available`。供应商明确报告的 0 可以保留，缺失不能填 0，缺失总量也不自行用输入输出相加冒充供应商报告。单轮 `usage` 汇总仅包含 `kind=chat` 的逻辑调用；任一聊天调用缺少某字段，该汇总字段保持 null。

本地 BGE-M3 与重排服务分别记录 `embedding`、`reranker` 调用和耗时；目前适配器没有统一 Token 用量返回，其 usage 明确为 unknown，且不混入聊天 Token 汇总。

耗时使用单调计时器。节点耗时、模型调用耗时、单轮耗时和 HTTP Span 各有范围，不能简单相加为新的总耗时。模型记录对应一次客户端逻辑调用；SDK 内部重试不拆成独立 HTTP 账单明细，也没有提供真实费用计算。

## 错误与生命周期

错误响应保留 `detail` 兼容字段，同时增加类型化 `error`：`code/message/request_id/trace_id/run_id/fields`。422 校验错误不回显原始输入、原始异常或供应商载荷。OpenAPI 声明了统一错误契约。

| 错误码 | 含义 |
| --- | --- |
| `VALIDATION_ERROR` | 请求字段无效 |
| `MODEL_NOT_CONFIGURED` | 根目录模型凭据尚未配置 |
| `MODEL_RATE_LIMITED` / `MODEL_TIMEOUT` | 上游限流或超时 |
| `MODEL_ACCESS_DENIED` / `MODEL_UNAVAILABLE` | 模型访问配置或上游服务错误 |
| `WORKFLOW_FAILED` | 未归类的图执行失败 |
| `RUN_RECORDING_UNAVAILABLE` | 建立运行记录失败，本轮尚未执行 |
| `RUN_RECORDING_FAILED` | 运行后续处理或记录保存未完成，须先核实业务结果 |
| `RUN_NOT_FOUND` | 当前工作区没有该运行记录 |
| `LOCAL_DEMO_ONLY` | 正式认证未实现，当前入口只允许本地演示 |

运行记录状态为 `running/succeeded/blocked/failed/cancelled`。合规拦截是 `blocked`，不等于模型调用失败。失败的模型调用保留安全错误码，原始异常内容不会写入 Span 或调用记录。JSON 和 SSE 都显式关闭生成器，避免延迟清理造成 ContextVar 串扰；取消时尽力保存终态。

仓储开始失败时不执行图；记录保存失败时不自动重放图。业务写入可能已发生，不能因为回复或日志失败就声称工单已回滚。若进程直接崩溃，运行可能停在 running、尚未终态保存的调用可能缺失；这份观测记录不是持久化执行器，也不能据此恢复任务。可靠检查点、幂等办理、后台执行和 SSE 续读仍属于后续步骤。

## 检查流水线

`.github/workflows/checks.yml` 在 push、pull_request 或手动触发时运行：

1. 后端：Python 3.12、固定依赖、冻结文件哈希、编译与单元回归。
2. 数据库：独立 pgvector PostgreSQL 服务、迁移 head、Alembic 一致性检查、隔离 schema 的真实 PostgreSQL 验证。
3. 前端：Node 24、`npm ci`、TypeScript/Vite 构建、Playwright Chromium 浏览器回归。

CI 不需要模型密钥或 GPU，也不在线下载知识源。原始公开文件未下载时，与原文件有关的集成用例会明确跳过；这不等于来源和模型集成已经验收。本机完整资料环境中本轮 68 项后端测试无跳过、9 项浏览器测试通过。

本地对应命令：

```powershell
cd E:\smart-cs-multi-agent
.\.venv\Scripts\python.exe scripts/check_backend.py
.\.venv\Scripts\python.exe -m alembic upgrade head
.\.venv\Scripts\python.exe -m alembic check
.\.venv\Scripts\python.exe scripts/verify_database_foundation.py
.\.venv\Scripts\python.exe scripts/verify_run_observability.py
cd frontend
npm run build
npm run test:e2e
```

本地浏览器测试默认使用 Edge；CI 通过 `PLAYWRIGHT_BROWSER_CHANNEL=chromium` 使用其安装的 Chromium。OpenTelemetry 默认不打印控制台 Span，按需设置根目录 `.env` 的 `OTEL_CONSOLE_EXPORT=true` 或配置 OTLP 接收器。

## 本轮证据

- 68 项后端回归通过，包含用量未知/部分/真实零、JSON/SSE 同 ID、脱敏错误、仓储重连、并发上下文、取消清理和记录开始失败不执行。
- 9 项浏览器回归与 React 构建通过。
- PostgreSQL 新迁移、隔离迁移与 Alembic 一致性检查通过。
- 一次真实知识问答产生 5 条模型记录：3 次聊天、1 次本地向量、1 次本地重排；3 次聊天供应商共报告输入 1561、输出 1675、合计 3236 Token，单轮约 21.1 秒。该数值仅描述这次运行，不代表质量、p95 或账单成本。
- 已重启本机应用并重新查询同一 PostgreSQL 运行记录，用量与 5 条调用均保留。

报告：`.local/checks/backend.json`、`.local/checks/observability-live.json`，CI 配置尚未在远端执行。运行示例可打开：

`http://127.0.0.1:8000/api/runs/6c69eddc6e1e46ec8b7f9d9d24581d38?user_id=observability-verification`

契约参考：[FastAPI 异常处理](https://fastapi.tiangolo.com/tutorial/handling-errors/)、[LangChain 模型与用量](https://docs.langchain.com/oss/python/langchain/models)、[GitHub setup-python](https://github.com/actions/setup-python)、[Playwright CI](https://playwright.dev/docs/ci-intro)。

第三步的 50 条人工金标准仍待独立复核，本步工程检查通过不会自动改变其标注状态。
