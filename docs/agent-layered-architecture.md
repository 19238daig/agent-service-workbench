# 售后协作台的 Agent 分层架构

售后协作台用 React 和 FastAPI 提供客服对话、订单与工单查询、售后自助和审批界面。LangGraph Supervisor 调度意图路由、知识检索、工单处理、合规审查四个模型角色。PostgreSQL 保存业务事实和运行状态，Redis 提供缓存与可选的任务传输。

本文按十层参考图说明代码职责，以启用了 PostgreSQL 的工作台为主。一次对话通常先由执行器领取任务，再进入 Agent 图。知识、工具和记忆由图节点按需调用，评估与监控跨越整条流程。实际部署可按配置启用向量检索、任务队列和外部追踪导出。

## 总览

```mermaid
flowchart TB
    A["1 接入层<br/>React · FastAPI · 鉴权 · SSE"]
    X["9 执行层<br/>RunService · RunExecutor · PostgreSQL 检查点"]
    C["2 上下文层<br/>身份 · 会话窗口 · 证据 · Prompt"]
    O["3 Agent 编排层<br/>LangGraph Supervisor · 任务依赖 · 审查分支"]
    M["4 模型层<br/>按角色配置 · 调用预算"]
    T["5 工具层<br/>只读查询 · 办理草稿"]
    K["6 知识层<br/>文档入库 · 向量召回 · 重排与引用"]
    S["7 语义层<br/>业务目录 · 参数与结果契约"]
    R["8 记忆层<br/>档案 · 摘要 · 来源 · 主动跟进"]
    E["10 评估与监控层<br/>运行事件 · 追踪 · Token · 回归评测"]

    A -->|提交或恢复| X
    X -->|记录事件供 SSE 订阅| A
    X --> C
    C --> O
    O -->|读取偏好与历史线索| R
    R -->|仅用于相关请求| C
    R -->|只读核验实时工单| T
    O -->|推理和审查| M
    O -->|解析任务与参数| S
    S -->|受权业务查询和草稿| T
    S -->|政策查证| K
    O -->|确认和必要审批通过| X
    X -.-> E
    M -.-> E
    K -.-> E
```

图中的层是逻辑职责。大部分后端模块与 FastAPI 同进程运行，后台知识任务可交给独立的 Celery Worker。

## 十层详解

### 1. 接入层（API / Interface Layer）

React 提供对话、工单、客服、管理和运行观测入口。FastAPI 校验请求结构，从登录会话取得用户身份，再检查角色、资源归属和浏览器来源。登录后，访问令牌用于 API 鉴权，刷新会话和跨站请求防护依赖 Cookie 与 CSRF 校验。

工作台用 `POST /api/runs` 提交消息，用 `GET /api/runs/{run_id}/events` 订阅 SSE 事件。提交接收后返回 `202` 和运行标识，浏览器可以依据 `Last-Event-ID` 或事件游标续读进度。`POST /api/chat` 提供直接请求入口。页面上的「查看本轮协作」展示实际运行节点与结果摘要。

代码入口：[工作台](../frontend/src/App.tsx) · [FastAPI](../src/smart_cs/api/main.py) · [认证](../src/smart_cs/api/auth.py) · [运行接口](../src/smart_cs/api/runs.py)

### 2. 上下文层（Context Layer）

每轮上下文以已登录账号、当前会话和当前消息为基础。上下文为当前问题、必要指令和输出预留空间，按由近及远选取最多 6 条历史消息。历史上限为 4096 个 UTF-8 字节，包含消息开销。每个会话另存最多 4 个订单和 4 个工单的编号与来源。旧检查点最多从本人本会话的 12 条消息提取候选。编号唯一时按当前登录身份重新查库，遇到歧义时请用户明确编号。

各节点按需组装 Prompt。意图路由读取上下文并提取任务候选。知识检索获得授权资料片段与回复风格，合规审查取得候选正文、业务事实或审批状态。用户身份来自认证上下文。订单归属、工单状态和金额从业务服务读取。

代码入口：[历史窗口](../src/smart_cs/agents/context.py) · [图输入与会话绑定](../src/smart_cs/services/chat.py) · [授权上下文](../src/smart_cs/services/access.py)

### 3. Agent 编排层（Orchestration Layer）

PostgreSQL 工作台从 `memory_recall` 节点开始。记忆节点能核实特定请求时，把结果送给合规审查。其他请求进入意图路由，再由 Supervisor 根据意图和任务依赖分派到对应分支。

| 角色 | 职责 |
| --- | --- |
| 意图路由 Agent | 识别问题类型，提取订单号、工单号等槽位，提出路由或任务候选。 |
| 知识检索 Agent | 按当前权限查资料，使用有效证据生成带引用的回答。 |
| 工单处理 Agent | 查询账号可访问的业务事实，或生成待确认的结构化办理草稿。 |
| 合规审查 Agent | 审查计划风险、出站内容和已提交的办理回执。 |

Supervisor 用明确的边和状态组织任务。复合任务最多 6 项，单计划最多 1 个写动作，调度预算最多 8 步。缺参数时先澄清并保留计划，前置任务失败时停止相关后续任务。涉及写入时，合规审查通过后进入用户确认及必要的独立人员审批，再由执行层提交。

代码入口：[Supervisor 与图边](../src/smart_cs/agents/supervisor.py) · [任务调度](../src/smart_cs/services/tasks.py) · [任务契约](../src/smart_cs/schemas/tasks.py) · [Agent 详细编排](agent-orchestration.md)

### 4. 模型层（Model Layer）

四个角色通过 LangChain 的 `ChatOpenAI` 接入兼容接口。可用 `MODEL_NAME`、`OPENAI_BASE_URL`、`OPENAI_API_KEY` 配置公共默认值，再通过 `INTENT_`、`KNOWLEDGE_`、`TICKET_`、`COMPLIANCE_` 前缀指定角色设置。角色使用不同供应商地址时，需要明确配置该角色的密钥。

运行策略控制模型并发、重试与耗时。正式客服对话还会按 `turn_id` 预留 Token，模型响应后依据上报用量结算。恢复同一轮时沿用已使用的额度，缺报的尝试保留占用。角色可以复用已配置的客户端，供应商变更通过显式配置完成。提供方输出经结构化解析和校验，工作台流式展示节点和运行事件。

代码入口：[模型配置与工厂](../src/smart_cs/models.py) · [调用策略](../src/smart_cs/performance/policy.py) · [模型调用封装](../src/smart_cs/observability/models.py)

### 5. 工具层（Tool Layer）

业务工具由类型化目录和服务端执行入口组成。`order_query`、`order_eligibility`、`ticket_query`、`ticket_list`、`ticket_events` 是只读工具。`ticket_create` 和 `ticket_transition` 先生成受保护的草稿。写入以已确认且必要审批通过的动作 ID 为入口，事务再次检查事实版本、权限和审批状态。

工作台可以通过 `/api/tools` 查看工具声明。在线订单和工单操作由 Python 业务服务完成。`mcp_server.py` 保存了进程内兼容工具注册和 JSON-RPC 风格调用入口。主动记忆技能 `ticket_follow_up` 复用工单只读工具。

代码入口：[工具目录](../src/smart_cs/tools/business.py) · [动作预检与只读调用](../src/smart_cs/services/actions.py) · [受保护写入](../src/smart_cs/services/execution.py)

### 6. 知识层（Knowledge Layer）

知识入库支持 PDF、HTML、Markdown 和文本。系统登记原件与哈希，解析并切片，再建立可激活的索引版本。查询时先在 SQL 中限制可见集合、文档版本和有效日期，再进行排序。

在启用了真实向量检索的环境，BGE-M3 负责嵌入，pgvector 使用精确余弦距离召回。可以选择 BM25 与向量结果的 RRF 融合，并使用 BGE Reranker 重排候选。知识 Agent 对候选证据生成答复，检查引用与支撑情况。证据不足时走澄清或保守答复。空库交付默认关闭 BGE 检索，可在导入授权文档、启动兼容模型服务并激活索引后开启。

代码入口：[文件解析](../src/smart_cs/ingestion/parsers.py) · [索引构建](../src/smart_cs/retrieval/indexes.py) · [向量查询](../src/smart_cs/retrieval/dense.py) · [混合召回](../src/smart_cs/retrieval/hybrid.py) · [引用与事实支撑](../src/smart_cs/retrieval/grounding.py)

### 7. 语义层（Semantic Layer）

语义目录集中定义订单、工单、退款资格、政策证据、说明书、办理草稿和执行回执。每项能力声明操作标识、中文说明、参数类型、必填槽位和读写范围。`resolver.py` 将自然语言候选转为类型化操作，并规范状态词。例如「待处理」映射为 `created`。

Agent、工具和工作台复用同一目录。`GET /api/semantic/catalog` 为当前登录身份返回可见的操作和状态标签，`SemanticService` 负责把类型化请求交给实际查询服务。业务事实与规则由订单、工单和资格服务提供。业务概念及关联目前通过代码目录、Pydantic 契约与 PostgreSQL 关系表达。

代码入口：[业务目录](../src/smart_cs/semantic/catalog.py) · [契约](../src/smart_cs/semantic/contracts.py) · [参数解析](../src/smart_cs/semantic/resolver.py) · [语义查询服务](../src/smart_cs/semantic/service.py)

### 8. 记忆层（Memory Layer）

| 记忆层次 | 本项目的实现 |
| --- | --- |
| 会话元数据 | 本轮会话标识和按时区计算的日期，用于解释「今天」等请求。 |
| 结构化档案 | 保存明确确认的回复风格、主动跟进偏好。版本记录可按生效时间和系统记录时间查询。 |
| 近期对话摘要 | 最近 30 天的工单或政策主题、状态和来源。主动查询默认最多使用 3 项。 |
| 滑动窗口 | 当前会话近期原文在本轮 Prompt 中的截取视图，由上下文层负责读取。 |

PostgreSQL 的 `memory_events` 保存追加式记忆事件，`memory_profile_versions` 和 `memory_summaries` 可由账本重建。聊天原文仍在会话表里。偏好修正使用新版本，保留时间和来源，读取按用户隔离。

主动跟进是一个版本化的只读技能。问「上次那张」时，记忆节点通过本人近期摘要定位一张工单，再查当前状态。问「还有哪些」，或已开启提醒的用户在新对话中问候时，节点按在办状态查询本人列表。技能最多做两次只读调用，时限为 5 秒，并记录调用、相关来源与停止结果。具体示例见[四层记忆与主动工单助理](agent-memory.md)。

代码入口：[记忆节点](../src/smart_cs/memory/agent.py) · [账本与视图](../src/smart_cs/memory/ledger.py) · [记忆接口](../src/smart_cs/api/memory.py) · [记忆设计与例子](agent-memory.md)

### 9. 执行层（Runtime Layer）

这一层有两条任务路径。**对话运行**由 `RunService` 写入 PostgreSQL，再由 FastAPI 进程内的 `RunExecutor` 领取。**知识后台任务**由 PostgreSQL 先记录权威状态，dispatcher 投递到独立的任务 Redis，Celery Worker 领取并处理。知识任务可通过 Compose 的 `jobs` 配置启用。

对话使用账号与 `client_request_id` 识别重复提交。运行租约、心跳和执行令牌约束竞争任务。LangGraph 检查点保存在 `smart_cs_checkpoints` schema，会话执行通过 PostgreSQL 锁保护。连接断开后，浏览器可以重新订阅已持久化事件。取消和恢复由明确的 POST 命令触发。

业务写入由专门的事务服务执行。确认、审批与事实版本满足条件后，提交工单、状态事件与执行回执。重复执行按动作 ID 返回既有结果。后台 Worker 用受限的数据库账号，部署配置为 Worker 设定容器资源限制。

代码入口：[提交、取消与订阅](../src/smart_cs/durable/service.py) · [对话执行器](../src/smart_cs/durable/executor.py) · [PostgreSQL 检查点](../src/smart_cs/persistence/postgres.py) · [后台任务](../src/smart_cs/background/) · [容器配置](../deploy/compose.delivery.yml)

### 10. 评估与监控层（Evaluation & Observability Layer）

请求使用 `request_id`、`trace_id` 和 `run_id` 关联 API、节点和模型调用。运行与事件写入数据库，工作台可展示实际执行路径。`model_call_records` 保存调用耗时、状态和供应商上报用量，`model_budget_attempts` 保存轮次额度预留与结算，`tool_call_records` 保存查询、预检、提交与回执重放的实际结果。管理员可查看延迟、已报告用量、额度占用和业务工具统计。费用金额以供应商计费为准。 [批次 5 验收记录](implementation-history/25-performance.md#批次-5-模型额度与业务工具审计)

项目支持 OpenTelemetry span 和可选的 OTLP 导出。离线评测覆盖路由命中率、宏平均 F1、检索证据、合规拦截、延迟和用量。质量结论需附评测集范围、样本量和失败记录。`/health/live` 检查应用进程，`/health/ready` 汇总依赖状态。真实模型问答通过实际提交消息验收。

代码入口：[请求关联与错误响应](../src/smart_cs/api/observability.py) · [模型用量](../src/smart_cs/observability/models.py) · [OpenTelemetry](../src/smart_cs/tracing/otel_config.py) · [性能面板汇总](../src/smart_cs/performance/dashboard.py) · [评测指标](../src/smart_cs/evaluation/quality.py)

## 一次请求怎样流转

以顾客在新对话发送「请帮我跟进上次的工单」为例。顾客登录后，记忆节点从本人其他会话的近期摘要定位工单。缺少线索时，工作台请顾客补充工单号。

```mermaid
sequenceDiagram
    participant B as React 工作台
    participant A as FastAPI
    participant P as PostgreSQL
    participant X as RunExecutor
    participant G as LangGraph 记忆与合规节点
    participant T as 工单只读工具

    B->>A: POST /api/runs 并携带请求标识
    A->>A: 校验登录主体和请求
    A->>P: 保存用户消息与排队运行
    A-->>B: 202 与运行 ID
    par 订阅运行进度
        B->>A: GET /api/runs/{run_id}/events
        A->>P: 按序号读取运行事件
    and 执行本轮请求
        X->>P: 领取任务并恢复图上下文
        X->>G: 提交本轮消息和已认证身份
        G->>P: 读取本人偏好和近期摘要
        G->>T: 按当前账号核验工单
        T->>P: 查询实时状态和归属
        T-->>G: 返回受权的工单事实
        G-->>X: 合规审查后的答复和节点摘要
        X->>P: 写入终态、回复和来源记录
    end
    A-->>B: SSE 返回进度和最终答复
```

如果请求是「查询这笔订单是否符合退款条件，并为我提交申请」，编排会先核对订单和资格，再准备草稿。用户确认和必要的人员审批通过后，执行层复核并保存办理回执。工单查询分支只读，退款申请分支覆盖业务申请与审批，实际资金划拨需要连接支付系统。

## 数据和部署边界

| 数据或组件 | 落点 |
| --- | --- |
| 业务事实与可审计写入 | PostgreSQL 的 `orders`、`tickets`、`ticket_events`、`action_requests`、`approvals`、`action_executions`。 |
| 会话、图状态与运行追踪 | `chat_sessions`、`chat_messages`、`chat_turns` 保存会话。`run_controls`、`run_events`、`execution_runs`、`model_call_records` 保存运行记录，图状态保存在检查点 schema。 |
| 用户记忆与知识索引 | 三张记忆表保存账本和视图。`knowledge_documents`、`knowledge_chunks`、`knowledge_embeddings`、`retrieval_indexes` 保存知识版本、切片、向量和索引。 |
| 缓存与后台任务 | 业务 Redis 可缓存签名的排序标识，命中后从当前授权数据恢复证据。独立任务 Redis 用于队列传输，任务状态落在 `background_jobs` 和 `background_job_events`。 |
| 部署入口 | 应用镜像内含 React 构建产物和 FastAPI。Compose 基础启动使用 PostgreSQL、Redis 和 app，按需要启用后台任务、BGE 服务和追踪导出。 |

运行图解释了一个问题怎么分派，数据权威说明了哪个结果可以作为业务依据。结合这两点面试时可以举两个例子。工单旧摘要用于找线索，数据库里的实时状态用于回答。模型批准建议形成可审查草稿，确认与审批通过后由事务执行服务产生最终回执。

延伸阅读：[工程架构](architecture.md) · [语义层设计](semantic-layer-design.md) · [售后自助处理](self-service.md) · [部署说明](deployment.md) · [验收证据](portfolio/evidence.md)
