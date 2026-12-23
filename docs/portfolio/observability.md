# 可观测性：一次 run 的 trace

> 目的：把已有的 OpenTelemetry span 变成面试官能看懂的一张图：一次请求经过哪些节点、每个节点耗时、run_id 与 trace_id 如何关联。
> 对应 JD 关键词：工程落地、可观测性、调试与排障。

## 1. 现有能力

- `src/smart_cs/tracing/otel_config.py`：TracerProvider、OTLP gRPC 导出、`trace_agent_call` 装饰器；
- 每个 Agent 方法一个 span，记录 `agent.name`、`agent.duration_ms`、输入/输出大小；
- `observability.context.RunObservation` 记录逐次模型调用、token usage、预算；
- 运行记录、SSE 事件、模型调用记录都带 `run_id` / `trace_id` / `request_id`。

## 2. 本次补充

| 文件 | 作用 |
|---|---|
| `docker-compose.observability.yml` | 本地 Phoenix（OTLP + UI），默认不启动 |
| `scripts/demo_trace.py` | 生成一条固定 trace，打印 `trace_id`，可导出到 Phoenix |

## 3. 使用

```powershell
# 0. HTTP OTLP 导出器（可选依赖）
.\.venv\Scripts\python.exe -m pip install -r requirements-observability.txt

# 1. 启动 Phoenix（可选）
docker compose -f docker-compose.observability.yml up -d

# 2. 生成一条真实聊天 trace（HTTP OTLP，已验证）
$env:OTEL_EXPORTER_OTLP_ENDPOINT="http://127.0.0.1:6006/v1/traces"
.\.venv\Scripts\python.exe scripts/demo_full_trace.py

# 3. 打开 UI
# http://127.0.0.1:6006
```

> 本地 compose 设置了 `PHOENIX_ENABLE_AUTH=false`。容器绑定通配地址时 Phoenix 默认开启认证，会导致 OTLP 401；只在本机演示时关闭。

没有 Docker 时，用控制台导出验证 span：

```powershell
$env:OTEL_CONSOLE_EXPORT="true"
$env:OTEL_EXPORTER_OTLP_ENDPOINT=""
.\.venv\Scripts\python.exe scripts/demo_trace.py
```

预期看到：

- 根 span `demo_chat_turn`；
- 子 span `demo_intent_router`、`demo_knowledge_rag`；
- 属性 `demo.route`、`demo.documents`；
- 控制台输出的 `trace_id`。

## 4. 在真实聊天链路里看什么

启动应用并发一条消息后，在 Phoenix 里按 `trace_id` 查：

| 观察点 | 说明 |
|---|---|
| 节点耗时 | `intent_router` → `knowledge_rag` / `ticket_handler` → `compliance_check` → `synthesize` |
| 模型调用 | 每个角色的模型别名、token、延迟 |
| 工具调用 | 订单/工单查询与参数 |
| 审批中断 | `approval_gate` 是否出现、是否停在待确认 |
| 错误 | 哪个节点抛错、错误码 |

## 4.1 一次完整 trace 的验证（2026-12-07）

`scripts/demo_full_trace.py` 用真实模型跑了一条退款草稿请求，trace ID `cdbc290af3adbf95a5347c5dfcb98dad`，Phoenix 中可见 11 个 span：

| Span | 说明 |
|---|---|
| `demo_full_chat` | 根 span，33.3s |
| `agent.intent_router.classify` | 意图路由 |
| `agent.ticket_action_plan.plan_turn` | 工单计划 / 工具参数 |
| `agent.compliance_action_review.review_action` | 动作合规审查 |
| `agent.compliance_process.process` | 出站内容审查 |
| `agent.supervisor_synthesize.synthesize_response` | 汇总回复 |
| `agent.approval_gate.__call__` | 审批中断（停在待确认） |

证据：[Phoenix trace 截图](phoenix-trace.png)。这次 trace 停在审批门，没有执行退款。

## 5. 实现说明

- Phoenix 用于本地开发调试与链路分析；
- 不发送 Prompt 全文、模型推理内容、未审查草稿到 trace；
- 当前覆盖 OTel span 导出与审批门调用链，告警与长期存储可按部署环境接入；
- `demo_full_trace.py` 覆盖导出链路验证。

## 6. 面试一句话

> 我的每个 Agent 节点都有 OTel span，run 记录里能按 `run_id` 关联到模型调用、工具调用和 trace_id。我用 Phoenix 本地起了一个 trace 查看器，排障时能直接看到"卡在哪个节点、哪次模型调用、token 和延迟多少"，而不是只看一条最终回复。
