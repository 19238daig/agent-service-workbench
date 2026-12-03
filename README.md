# 售后协作台 · Aftercare Agent Desk

售后协作台是一个面向电商的多 Agent 客服系统。顾客可以在工作台查资料、跟进订单和工单，也能提交售后申请。

[本地启动](#本地启动) · [Agent 编排](#四个-agent-与记忆节点的编排图) · [记忆与语义层](#四层记忆与业务语义) · [本次更新](#本次更新) · [验证与部署](#验证与部署)

## 项目背景

包装里少了一本说明书，顾客通常只需要拿到对应型号的文件。配送规则和退款进度也经常有人问。遇到商品破损、赔偿或退款申请，客服还需要核对订单、确认顾客的诉求，并视情况交给独立人员审批。聊天记录和工单分开时，接手的客服往往要把这些问题再问一遍。

顾客可以自己查找说明书，下载后确认问题是否解决。需要人工判断时，顾客确认转交，接手的客服就能从工单看到诉求、已核实的订单信息和接下来要查的事项。

## 能用来做什么

| 应用场景 | 用户怎么用 | 系统如何处理 |
| --- | --- | --- |
| 找商品说明书 | 「包装里缺少说明书，帮我找型号 DEMO-X1 的说明书。」 | 按完整型号找已发布的公开文件。顾客下载并确认解决后，系统会更新符合条件的原工单。没有关联工单时，系统新建一张已解决的工单。 |
| 查询售后政策 | 「这个商品收到后，哪些情况可以申请退货？」 | 从已启用的知识库查找相关资料，回答时附上来源。依据不足时，系统会请顾客补充信息，或回复暂时无法确认。 |
| 查订单或工单 | 「请查询我这张工单的处理进度。」 | 先核对账号归属，再查数据库里的当前状态。缺少必要的编号时，请顾客补充。 |
| 接续上一轮售后 | 「请帮我跟进上次的工单。」 | 用本人近期跨会话摘要定位工单，重新核验状态。缺少历史线索时查询该账号的近期工单。 |
| 提交退款申请 | 「请帮我为这笔订单提交退款申请。」 | 核对订单并生成申请草稿。顾客确认且必要审批通过后，系统记录办理结果。 |
| 商品破损或需要赔偿 | 「收到的包裹破损了，请转人工客服。」 | 顾客确认转交后，工单会附上问题摘要、已核实的订单信息和待核实事项。 |

顾客在「客服对话」提问，在「我的工单」查看进度，也可以直接打开「售后自助处理」。客服从工作台接手工单，管理员按权限发布资料、管理版本。

## 本次更新

本次发布包含架构改进批次 0–5。已有会话继续使用原有任务协议，新建会话默认使用 `finite-tasks-v2`。真实模型质量、容量和回退表现需要在目标环境进行试用验收。

| 改动 | 在工作台上怎么验证 |
| --- | --- |
| 生效政策与原文引用 | 用已发布政策回答售后时效，点击引用核对原文、版本及可用的页码定位。证据不足时，界面显示对应子任务未完成。 |
| 复合问题与条件办理 | 发送「退款多久到账？同时查询我的订单」。即使缺少时效政策，系统也能独立返回有权查看的订单结果。若明确说「符合条件才提交」，规则核验通过后才生成待确认草稿。 |
| 会话引用与主动记忆 | 第一轮查询具体工单，下一轮问「这张工单后来怎样了」。同一会话可承接前一轮核验过的编号。新会话的主动跟进会检查用户偏好和账号归属。 |
| 持久运行与排队期限 | 发送消息后刷新或暂时断网，页面按事件游标续读。队列满时保留输入并提示稍后重试。 |
| 模型额度与工具审计 | 管理员在「运行观测」查看额度预留、结算、待核实和超额量，以及工具调用的命中、拒绝、失败和回执重放情况。 |

## 四个 Agent 与记忆节点的编排图

在 PostgreSQL 部署中，LangGraph 先进入记忆节点，读取当前账号生效的档案，并判断是否需要跨会话查证。能直接完成记忆查询时，结果送交合规审查。常规问题由意图路由 Agent 判定任务，Supervisor 按依赖分派。例如先查退货政策，再核对订单并生成工单草稿。

```mermaid
flowchart TD
    CHAT["客服对话"] --> MEMORY["主动记忆节点"]
    MEMORY -->|常规请求| INTENT["意图路由 Agent"]
    MEMORY -->|已核验的记忆或工单结果| COMPLIANCE
    INTENT --> ROUTE["Supervisor 分派"]
    ROUTE -->|政策、商品资料| KNOWLEDGE["知识检索 Agent"]
    ROUTE -->|订单、工单、业务办理| TICKET["工单处理 Agent"]
    ROUTE -->|需澄清或直接审查| COMPLIANCE["合规审查 Agent"]
    KNOWLEDGE -->|证据与候选回答| COMPLIANCE
    TICKET -->|业务结果或待审查动作| COMPLIANCE
    COMPLIANCE --> SUMMARY["Supervisor 汇总回复或待确认草稿"]
```

聊天页会列出本轮实际执行的节点。需要办理业务时，服务端在顾客确认和必要审批完成后执行动作，再由合规审查 Agent 复核办理结果。完整的节点和任务分支见[详细编排图](docs/agent-orchestration.md)。

### 为什么用 LangGraph

LangGraph 负责图状态、条件分支和暂停恢复。项目在 `StateGraph(AgentState)` 中定义业务流程，由自有 Supervisor 分派任务。PostgreSQL 保存 LangGraph 检查点，业务服务独立校验访问权限、审批条件与事务幂等。模型接入由 `langchain-openai` 完成，四个角色可以使用同一个兼容接口，也可以分别配置模型名。

| Agent | 主要职责 | 模型配置变量 |
| --- | --- | --- |
| 意图路由 | 判断请求类型，识别独立任务及条件依赖 | `INTENT_MODEL_NAME` |
| 知识检索 | 获取当前可用的业务资料，生成带来源的回答 | `KNOWLEDGE_MODEL_NAME` |
| 工单处理 | 查询本人订单或工单、核验办理前提、拟定动作草稿 | `TICKET_MODEL_NAME` |
| 合规审查 | 检查回复、拟执行动作和办理结果 | `COMPLIANCE_MODEL_NAME` |

角色模型名为空时继承 `MODEL_NAME`。`requirements.lock.txt` 锁定 LangGraph 1.2.21。维护图时需要同时考虑节点状态、历史检查点兼容和重试路径。审批续跑会重复执行节点开头，业务写入由执行服务保护。 [锁定依赖](requirements.lock.txt) · [Supervisor](src/smart_cs/agents/supervisor.py) · [执行服务](src/smart_cs/services/execution.py) · [LangGraph 中断与恢复](https://docs.langchain.com/oss/python/langgraph/interrupts)

## 四层记忆与业务语义

| 记忆层 | 保存或读取什么 |
| --- | --- |
| 会话元数据 | 本轮会话标识和按时区计算的日期，用于解释「今天」。 |
| 结构化档案 | 用户明确确认的回复风格和主动跟进设置。每次变更有来源、版本、生效日期和记录时间。 |
| 近期摘要 | 近 30 天的结构化工单和政策记录。主动查询默认最多取 3 条，附对应的事件来源。 |
| 滑动窗口 | 短窗口按会话协议和上下文预算装入近期消息。当前轮结构化任务与最近核验结果也用于路由和引用解析。 |

记忆事件追加到 `memory_events`。`memory_profile_versions` 和 `memory_summaries` 可由账本重建。通过 `GET /api/memory/profile` 的 `valid_on` 查询某天生效的偏好，再加 `known_at` 可以回看系统在指定时刻掌握的版本。现有会话保存聊天原文。账本按账号隔离，摘要从启用迁移后开始积累。

主动工单跟进是一个只读技能。用户开启后，新对话中的问候可以触发查询。记忆节点先从历史记录寻找同一账号的工单线索，再用工具核验当前状态。单轮最多两次只读调用，节点总时限为 5 秒。

在工作台发送 `请记住：主动提醒我跟进工单`，再新建对话发送 `你好`。点「查看本轮协作」，可以看到主动记忆节点及其核验结果。发送 `请记住：只在我询问时提醒跟进工单`，可改回按需查询。日期偏好的写入、更正和接口示例见[记忆设计](docs/agent-memory.md)。

语义层统一订单、工单、退款资格等操作定义与状态标签。意图候选先经过参数校验，业务服务按当前用户权限查询或生成草稿。界面可用 `GET /api/semantic/catalog` 读取工单状态定义，办理动作交由事务与审批服务执行。[语义目录与契约](src/smart_cs/semantic/)

## 客服系统的处理流程

普通聊天交给 Agent 处理。顾客在聊天里明确提出找说明书或转人工时，可以进入自助流程，也能从侧栏或已有工单打开同一入口。

```mermaid
flowchart TD
    ENTRY["顾客登录工作台"] --> SELECT{"请求入口"}
    SELECT -->|普通对话| CHAT["Agent 编排"]
    SELECT -->|售后自助| SELF["核对型号或整理转交信息"]
    CHAT --> RESULT{"本轮处理结果"}
    RESULT -->|查询、澄清或拦截| REPLY["返回客服回复"]
    RESULT -->|提出办理草稿| APPROVAL["用户确认与必要审批"]
    APPROVAL -->|通过| EXECUTE["事务办理并复核结果"]
    APPROVAL -->|待审批或被拒绝| WAIT["保留当前状态，不执行办理动作"]
    SELF --> CHECK{"资料是否解决问题"}
    CHECK -->|下载后确认已解决| DONE["解决工单并记录事件"]
    CHECK -->|无匹配、未解决或需核实| HANDOFF["用户确认转人工"]
    HANDOFF --> STAFF["记录交接信息，分派客服或等待分派"]
```

React 前端把请求提交给 FastAPI，后端通过 SSE 把聊天进度推送到页面。说明书查询按完整型号匹配当前公开版本，顾客确认解决时，服务端会再查一次资料有效性和工单状态。[售后自助处理说明](docs/self-service.md)

### 查询、办理和转人工分别保存什么

| 用户操作 | 保存结果 |
| --- | --- |
| 询问售后政策或查询订单、工单 | 保存对话和运行事件，订单及工单状态保持原样。 |
| 查找或下载说明书 | 系统先记录本次自助请求，收到明确确认后再写入工单。 |
| 确认说明书已解决 | 系统写入工单状态和处理事件。重复确认会拿到原来的回执。 |
| 确认提交退款申请 | 系统保留确认和审批记录。办理完成后，更新工单并保存结果。 |
| 确认转人工 | 工单记录交接内容。分派成功时会记录处理人。受审批保护的原工单保留当前业务状态。 |

项目使用演示业务规则，退款流程覆盖申请和审批。实际资金划拨需接入支付系统。资料下架、工单版本已变更或权限校验失败时，服务端会拦截相应写入，页面根据情况提示刷新或转人工。

## 运行恢复、限流与审计

1. 浏览器用 `POST /api/runs` 提交问题及本次提交的请求键。服务在 PostgreSQL 事务中检查重复提交、用户活动运行数和全局排队数。重复提交返回原运行，超过限制时返回 `429` 和 `Retry-After`。
2. 运行进入队列后，通过 `GET /api/runs/{run_id}/events` 接收 SSE。断线后用 `Last-Event-ID` 续读。提交响应丢失时，前端可用 `GET /api/runs/by-request/{client_request_id}` 找回同一运行。
3. 默认每个账号最多 2 个活动运行，全局最多 8 个待执行运行，排队上限为 60 秒。排队超时会保存 `RUN_QUEUE_EXPIRED` 事件。用户重新排队时，服务复用原对话轮次。
4. 每轮默认为 50,000 Token、最多 16 次聊天模型尝试，单次输出最多 3,072 Token。发送前预留额度，收到供应商用量后结算。已经发出但缺少可靠用量的调用标记为待核实。实际费用以供应商账单为准。
5. 工具审计保存操作、结果、原因码、耗时和关联编号。受保护业务的首次办理记录与写入结果一并提交，重复执行可以返回原回执。

[运行接口](src/smart_cs/api/runs.py) · [排队配置](src/smart_cs/durable/policy.py) · [默认模型额度](src/smart_cs/performance/profile.json) · [额度和工具账本迁移](migrations/versions/0019_usage_and_tool_ledger.py)

## 技术栈

前端用 React、TypeScript 和 Vite，后端用 Python、FastAPI 和 LangGraph。

知识库可以解析 PDF、HTML 等文件。向量检索使用 BGE-M3 和 PostgreSQL 的 pgvector 扩展，也可以启用 BM25 / RRF 混合检索和 BGE 重排序。PostgreSQL 同时保存业务记录、会话和运行事件，Redis 用于缓存，Celery 负责后台任务。

### 知识检索的两种运行方式

- `RAG_ENABLED=false` 时，PostgreSQL 使用词法检索，可以在小规格服务器上试用已发布资料。可用证据仍受有效期、发布状态和来源约束。缺少可核验出处时，政策子任务会说明证据不足。
- `RAG_ENABLED=true` 时可以使用 BGE 向量模型和重排序。先准备模型服务、导入授权资料并建立对应索引，再按实际负载选择向量或混合检索配置。

[资料入库](src/smart_cs/ingestion/) · [数据库词法检索](src/smart_cs/retrieval/database_lexical.py) · [证据约定](src/smart_cs/retrieval/evidence.py)

## 本地启动

以下命令以 Windows PowerShell 为例。先安装 Git、Python 3.12、Node.js 24 和 Docker Compose，再克隆项目并进入仓库目录。

```powershell
git clone https://github.com/19238daig/agent-service-workbench.git
Set-Location agent-service-workbench
```

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.lock.txt
.\.venv\Scripts\python.exe -m pip install -e . --no-deps
if (-not (Test-Path -LiteralPath '.env')) { Copy-Item .env.example .env }
```

要使用 AI 对话，先在项目根目录的 `.env` 中填写 `OPENAI_API_KEY`、`OPENAI_BASE_URL` 和 `MODEL_NAME`。接着启动数据库、构建前端、创建演示账号并运行服务。

```powershell
.\.venv\Scripts\python.exe -m smart_cs.foundation configure
docker compose -p smart-cs-foundation up -d --wait postgres redis
.\.venv\Scripts\python.exe -m smart_cs.delivery init
Push-Location frontend
npm ci
npm run build
Pop-Location
.\.venv\Scripts\python.exe scripts/manage_accounts.py bootstrap
.\.venv\Scripts\python.exe -m smart_cs.delivery serve
```

按初始化脚本的提示在本机查看账号凭据，然后打开[客服工作台](http://127.0.0.1:8000/)登录。调试接口时可查看[FastAPI 接口文档](http://127.0.0.1:8000/docs)。

| 入口 | 用途 |
| --- | --- |
| `http://127.0.0.1:8000/` | 本地运行的 FastAPI 和已构建的前端。 |
| `http://127.0.0.1:18000/` | Docker Compose 默认在部署主机回环地址发布的工作台。远程部署可通过 SSH 转发访问。 |
| `GET /health` | 检查进程及聊天配置。通过登录并发送消息验收上游模型。 |

### 演示说明书自助

服务启动后，再打开一个 PowerShell 窗口，进入项目根目录。以下命令会把一份虚构型号的说明书录入本地演示用的 PostgreSQL。

```powershell
.\.venv\Scripts\python.exe scripts/seed_self_service_demo.py
```

1. 用普通用户登录，打开「售后自助处理」。查找 `DEMO-X1`，下载说明书，勾选确认后点击「确认已解决」。
2. 到「我的工单」查看「已解决」状态和对应的处理记录。
3. 查找未录入的 `DEMO-X2`。页面提示找不到匹配资料，此时可以提交转人工。用接到工单的客服账号登录，在「客服工作台」查看交接内容。

试用政策问答时，先导入有使用权限的资料，并在知识管理中发布有效版本。启用向量检索时还需建立向量索引。要查订单和工单，需要准备归属于登录账号的业务数据。

### 角色与账号

| 角色 | 可体验的功能 |
| --- | --- |
| 顾客（`customer`） | 聊天、查本人业务、售后自助、提交待确认申请并跟进状态 |
| 客服（`support`） | 接手转交、查看本人负责的工单、按权限处理或参与审批 |
| 管理员（`admin`） | 运营总览、知识发布和版本管理、运行及工具审计 |

开发环境的 `bootstrap` 会在本机保存账号凭据。为单独的试用者开通账号，可以执行 `python scripts/manage_accounts.py create --role customer --login visitor01`。Docker 部署使用应用容器内同一个脚本。

## 代码导航

| 路径 | 内容 |
| --- | --- |
| `frontend/src/` | 客服对话、售后自助及各角色的工作台 |
| `src/smart_cs/agents/` 与 `src/smart_cs/api/` | Agent 编排与 FastAPI 接口 |
| `src/smart_cs/memory/` 与 `src/smart_cs/semantic/` | 记忆读写、主动跟进与业务语义契约 |
| `src/smart_cs/durable/` 与 `src/smart_cs/persistence/` | 持久化执行、SSE 事件和会话记录 |
| `src/smart_cs/services/` 与 `src/smart_cs/repositories/` | 工单、审批、自助处理及事务写入 |
| `src/smart_cs/ingestion/` 与 `src/smart_cs/retrieval/` | 文件入库、检索与引用 |
| `migrations/` 与 `deploy/` | 数据库迁移和部署配置 |
| `tests/` 与 `frontend/e2e/` | 后端自动化测试和浏览器回归测试 |

## 验证与部署

```powershell
.\.venv\Scripts\python.exe scripts/check_source_snapshot.py
```

后端契约检查覆盖动作审批、任务协议兼容、检索和额度逻辑。浏览器用例使用固定的接口响应。带事务锁与数据库迁移的场景用独立 PostgreSQL 验证。前端构建和 Playwright 检查在 `frontend` 目录执行。

```powershell
npm ci
npm run build
npx playwright install chromium
$env:PLAYWRIGHT_BROWSER_CHANNEL='chromium'
npm run test:e2e
```

### Docker 和公网访问

首次容器部署依次生成独立环境配置、构建镜像、启动 PostgreSQL 与 Redis、执行 `init` 迁移，再启动应用。已有实例升级时，先备份 PostgreSQL 和部署配置，保留持久卷，使用新镜像运行迁移至 `0019_usage_and_tool_ledger`，再更新应用容器。[容器部署说明](docs/deployment.md)

对外试用时，由 Caddy 或 Nginx 在 `443` 处理 HTTPS 并转发到部署主机的 `127.0.0.1:18000`。应用设置 `DELIVERY_APP_MODE=pilot`，配置精确的 HTTPS Origin、安全 Cookie 和可信反代地址。用外部设备验证 HTTPS、普通用户登录和流式回复，再核对不同账号的数据隔离。

仓库提供源码、`.env.example` 和合成回归夹具。模型密钥、真实账号凭据、业务数据集、数据库卷、正式知识文档和模型权重由部署环境单独管理。

## 来源与许可

这个项目以上游的四 Agent 设计为基础，用 Python 实现了售后知识库、工单和自助处理。代码继续使用 MIT 许可证，并保留上游版权声明。[上游项目](https://github.com/bcefghj/smart-cs-multi-agent) · [MIT 许可证](LICENSE)
