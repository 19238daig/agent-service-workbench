# Python 部署指南

## 本地开发

所有命令从项目根目录执行，环境和配置分别是 `.venv/`、`.env`。

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.lock.txt
.\.venv\Scripts\python.exe -m pip install --no-deps -e .
# 已有 .env 时不要覆盖。
Copy-Item .env.example .env
Set-Location frontend
npm ci
npm run build
Set-Location ..
.\.venv\Scripts\python.exe start.py --open-browser
```

已配置的电脑可直接双击根目录“启动智能客服.cmd”。聊天页面是 <http://127.0.0.1:8000/>，接口文档在 `/docs`。
虚拟环境只在当前电脑使用，不要直接搬动；更换机器时按固定依赖重建。

## 容器交付（第27步）

完整的新环境安装、隔离恢复和验收命令见[第27步实施记录](implementation-history/27-deployment-and-restore.md)。推荐使用独立交付Compose，避免与当前8000端口和数据库卷混用：

```powershell
.\.venv\Scripts\python.exe scripts/prepare_delivery.py
docker compose --project-directory . --env-file .local/delivery/environment.env -f deploy/compose.delivery.yml -p smart-cs-delivery build app worker
docker compose --project-directory . --env-file .local/delivery/environment.env -f deploy/compose.delivery.yml -p smart-cs-delivery up -d --wait postgres redis job-redis
.\.venv\Scripts\python.exe scripts/delivery_drill.py fresh
```

交付环境默认使用18000端口和65432数据库端口，命名卷与原项目隔离。配置位于`.local/delivery/environment.env`，不会改写根目录`.env`；有本机模型配置时只复制必要模型项到运行时配置，不写入镜像。账号保存在私密文件中，不在终端打印密码。首次空库默认RAG关闭，须按第12步导入真实资料并建索引后再开启；从已有备份恢复可继续使用原索引。

### 首批用户试用

试用使用单独的 Compose 项目名和空数据库卷。镜像不含 `data/`，`init` 只运行迁移、初始化检查点和授权。原来的演示演练仍通过只读挂载本地演示数据显式加种，试用模式拒绝 `--seed`。

在部署环境的 `.local/delivery/environment.env` 中设置以下选项。域名换成反向代理实际对用户提供的地址，包含协议和非默认端口，不带结尾斜杠。模型配置和部署密钥也保存在该文件。

```dotenv
DELIVERY_APP_MODE=pilot
DELIVERY_APP_ORIGINS=https://support.example.com
DELIVERY_AUTH_COOKIE_SECURE=true
DELIVERY_RAG_ENABLED=false
# 当 RAG_ENABLED=false 时，轻量数据库词法检索最多授权的切片数（默认 512，最大 4096）。
DELIVERY_RAG_LEXICAL_MAX_CHUNKS=512
```

在新环境依次执行 `docker compose … build app`、`docker compose … up -d --wait postgres redis`、`docker compose … run --rm init`、`docker compose … up -d --wait app`。用 `docker compose … exec app python scripts/manage_accounts.py create --login <登录名> --role customer` 为首批用户逐个创建账号。管理员和客服分别使用相应角色。密码文件仅供部署人员读取，通过私密渠道交付给对应用户。

需要访客自助注册时，在部署环境文件中设置 `AUTH_REGISTRATION_ENABLED=true`。自助注册只能创建 `customer` 角色，`role` 等额外字段会被拒绝，且受登录限流和 Origin 校验保护。`AUTH_MIN_PASSWORD_LENGTH` 默认 12，可在本地演示环境降到 6；公开演示站不建议降低密码长度或使用简单密码，尤其当前 HTTP 演示环境不要复用真实密码。管理员重置口令时从标准输入读取，避免密码出现在命令历史：

```bash
read -rsp 'New password: ' PW; echo
printf '%s\n' "$PW" | $COMPOSE exec -T app python scripts/manage_accounts.py reset --login admin --password-stdin
unset PW
```

反向代理终止 HTTPS 后转发到主机的 `127.0.0.1:18000`。对 SSE 禁用缓冲，保持长连接，并覆盖来自客户端的转发头。部署时用 `DELIVERY_FORWARDED_ALLOW_IPS` 填写从应用容器实际看到的受信代理地址，核对登录限流看到的是客户端地址。PostgreSQL、Redis 和应用原始端口保持内网或回环访问。试用模式仅接受配置的浏览器来源、使用 Secure 登录 Cookie，并关闭演示信息接口和 API 文档。

### 小规格 ECS：远端 Embedding / Rerank API（可选）

默认模型提供方仍是本地 Ollama BGE-M3 与本地 `bge-reranker-v2-m3`。内存不足以常驻两个模型时，可显式切换到 HTTPS 远端 API（默认 `local`，不受影响；API Key 只保存在部署环境文件，不进入镜像或索引身份）：

```dotenv
DELIVERY_RAG_ENABLED=true
RAG_EMBEDDING_PROVIDER=remote
RAG_RERANK_PROVIDER=remote
RAG_REMOTE_API_URL=https://api.example.com/v1
RAG_REMOTE_API_KEY=<私密 API Key>
RAG_EMBEDDING_MODEL=bge-m3
RAG_RERANK_MODEL=bge-reranker-v2-m3
RAG_EMBEDDING_API_BATCH=16
RAG_REMOTE_TIMEOUT=60
RAG_RETRIEVAL_MODE=hybrid
RAG_RERANK_ENABLED=true
RAG_RERANK_MIN_SCORE=0.10
```

- Embedding 调用 OpenAI 兼容 `POST <base>/embeddings`（`{"model","input":[texts]}`，响应 `data[].embedding`，必须为 1024 维并归一化），端点/路径可用 `RAG_EMBEDDING_API_URL`、`RAG_EMBEDDING_API_PATH` 覆盖
- Rerank 调用 `POST <base>/rerank`（`{"model","query","documents":[...],"top_n":n}`），兼容 `results[].relevance_score/score` 或 `scores[]`；分数已在 0–1 时直接使用，否则按 sigmoid 归一化并记录在审计中，模型重排失败仍 fail-closed
- 索引身份记录为 `remote-api:<base>|<model>`（不含 Key）；远端模型身份或端点变化必须重新建索引
- 远端地址必须是 HTTPS（仅回环测试地址允许 HTTP），URL 中不得携带凭据、查询串或通配符

启用顺序（先用新环境创建一次性容器建索引并激活，再重建应用；否则应用启动时找不到活动索引会拒绝启动）：

```bash
COMPOSE="docker compose --project-directory . --env-file .local/delivery/environment.env -f deploy/compose.delivery.yml -f .local/delivery/compose.public.yml -p smart-cs-delivery"
$COMPOSE run --rm --no-deps app python -m smart_cs.rag_cli index --activate
$COMPOSE run --rm --no-deps app python -m smart_cs.rag_cli status
$COMPOSE up -d --force-recreate app
```

验证远端连通性、索引身份与重排序探测（会产生极少量 API 调用）：

```bash
$COMPOSE exec app python -m smart_cs.infrastructure check --deep --runtime-only
curl -fsS http://127.0.0.1:18000/health/ready
```

`/health/ready` 中 `embedding` 与 `reranker` 应显示 `engine: remote-api` 且 `index_compatibility` 为 `ready`。如需验证远端单次调用，可在容器内运行 `python -m smart_cs.rag_cli search --query "七日无理由退货"` 观察返回的 `search: hybrid_rrf` 与重排后结果。

### HTTPS 反向代理（Caddy，可选）

应用会给所有响应加 `X-Content-Type-Options: nosniff`、`X-Frame-Options: DENY`、`Referrer-Policy: same-origin`、`Permissions-Policy` 和最小 CSP（`frame-ancestors 'none'; base-uri 'self'; form-action 'self'; object-src 'none'`），文档下载接口自己的 `Content-Security-Policy: sandbox` 不会被覆盖。`Strict-Transport-Security` 在 `AUTH_COOKIE_SECURE=true` 或 `APP_MODE=pilot` 时自动启用，也可用 `SECURITY_HSTS=true/false` 显式覆盖。设置 `DELIVERY_FORCE_HTTPS=true`（应用内 `FORCE_HTTPS=true`）后，除容器健康检查 `/health/live` 外的明文请求会收到 308 跳转到 `https://`；只有反向代理已正确传递 `X-Forwarded-Proto: https` 时才应开启，否则会形成重定向循环。未启用 HTTPS 的公网站点不应承载明文登录和真实账号密码。

需要公网 HTTPS 时，将域名解析到 ECS，安全组放行 `80/443`（同时把 `22` 限制为管理 IP，删除无用的 `3389`），并在 `.local/delivery/environment.env` 增加：

```dotenv
DELIVERY_DOMAIN=support.example.com
DELIVERY_APP_ORIGINS=https://support.example.com
DELIVERY_AUTH_COOKIE_SECURE=true
DELIVERY_FORCE_HTTPS=true
DELIVERY_APP_MODE=pilot
```

不要加载把 18000 暴露到公网的 `.local/delivery/compose.public.yml`；`deploy/compose.delivery.yml` 默认只把 app 绑定到 `127.0.0.1:${DELIVERY_APP_PORT:-18000}`。启动 Caddy：

```bash
COMPOSE="docker compose --project-directory . --env-file .local/delivery/environment.env -f deploy/compose.delivery.yml -p smart-cs-delivery"
$COMPOSE -f deploy/compose.https.yml up -d --wait caddy
```

启动时只使用 `deploy/compose.delivery.yml` + `deploy/compose.https.yml`，不要加载 `compose.public.yml`。`compose.https.yml` 不参与普通部署，未配置 `DELIVERY_DOMAIN` 不影响 HTTP 部署的构建和启动。

`deploy/Caddyfile` 会自动申请和续期证书、把 HTTP 重定向到 HTTPS、开启 HTTP/2 与 gzip/zstd 压缩，并为带哈希的 `/assets/*` 设置长期缓存；SSE 转发使用 `flush_interval -1` 保持流式输出。若 ECS 无法直连 Docker Hub，先从可用镜像源拉取 `caddy:2.10-alpine` 并在本机 `docker tag` 成同名镜像。

验证：

```bash
curl -sSI https://support.example.com/ | grep -iE 'strict-transport|content-security|x-frame|x-content-type'
curl -sS -o /dev/null -w '%{http_code}\n' http://support.example.com/
```

第二条应返回 308/301 跳转。切到 `pilot` 前确认账号已创建，`DELIVERY_APP_ORIGINS` 与实际访问来源完全一致；`pilot` 会要求 Secure Cookie 并关闭 `/docs`、`/openapi.json` 与演示信息接口。`compose.https.yml` 会为 app 打开 `FORCE_HTTPS=true` 并默认把 `FORWARDED_ALLOW_IPS` 设为 `*`（因为 app 只绑定回环地址，只接受同项目 Caddy 容器转发）；如代理在宿主机或其它网络，请设置 `DELIVERY_FORWARDED_ALLOW_IPS` 为实际代理地址并核对登录限流看到真实客户端地址。

放量前用实际 HTTPS 域名完成登录、投诉登记、确认和重查历史，验证模型供应商、SSE、反向代理限流、备份恢复及资源余量。将合成订单与评测数据留在演练环境。上线前需独立核对真实政策、资料授权、人工客服接手和数据保留规则；当前工单只登记申请，不接通实际支付。知识库需要授权语料和兼容的嵌入、重排、索引。需要从界面后台入库时，再部署并验证独立任务 Redis、Worker 和 dispatcher。

镜像排除`.env`、`.venv`、本地备份与原始PDF/HTML/上传附件，以非root用户运行，包含构建好的React。原文件在命名卷中持久化；备份必须同时包含数据库、`data/`及`.local/background-jobs/`，不靠重新生成向量代替恢复。

根目录`docker-compose.yml`默认仅启动PostgreSQL和Redis；`app`需要显式`--profile app`，后台服务需要`--profile jobs`。宿主启动器已占用8000时，先停止它或设置`APP_PORT`为其他端口。`APP_ORIGINS`只接受精确来源，Compose会根据端口配置浏览器允许来源。Linux容器通过`host.docker.internal`访问本机BGE服务；宿主启动方式不变。

需要追踪界面时：

```powershell
docker compose --profile tracing up -d
```

另在 Compose override 中把 app 的 `OTEL_EXPORTER_OTLP_ENDPOINT` 设为 `http://jaeger:4317` 并重建 app。
Jaeger 页面为 <http://127.0.0.1:16686>。默认不启动追踪收集器。

## 入口

| 接口 | 功能 |
| --- | --- |
| `POST /api/chat` | 问答及工单请求 |
| `GET /api/history/{session_id}` | 会话历史 |
| `GET /api/tools` | 工具列表 |
| `POST /api/tools/call` | 调用示例工具 |
| `GET /api/metrics` | 指标及工具日志 |
| `GET /health` | 服务和模型配置状态 |

## 环境变量

| 名称 | 用途 |
| --- | --- |
| `OPENAI_API_KEY` | 模型密钥 |
| `OPENAI_BASE_URL` | OpenAI 兼容服务地址 |
| `MODEL_NAME` | 所有 Agent 的公共默认模型 |
| `INTENT_MODEL_NAME` | 意图识别模型，空时继承默认模型 |
| `KNOWLEDGE_MODEL_NAME` | 知识检索/答复模型 |
| `TICKET_MODEL_NAME` | 工单分析模型 |
| `COMPLIANCE_MODEL_NAME` | 合规审查/风险咨询模型 |
| `MODEL_USE_SYSTEM_PROXY` | 为 true 时使用系统代理，默认 false |
| `REDIS_URL` | 短期记忆 Redis，无法连接时使用内存 |
| `FAISS_INDEX_PATH` | 相对项目根目录的索引路径或绝对路径 |
| `HOST` / `PORT` | 监听地址和端口 |
| `OTEL_EXPORTER_OTLP_ENDPOINT` | 可选追踪收集器 |
| `SMART_CS_PROJECT_ROOT` | 非源码安装 / 容器中的项目根目录，容器为 `/app` |
| `RUN_MAX_ACTIVE_PER_USER` | 单账号最多同时占用 2 个活动运行，包括排队、执行和正在取消。 |
| `RUN_MAX_QUEUED` | 所有账号共用的等待队列，默认最多 8 个运行。 |
| `RUN_MAX_QUEUE_SECONDS` | 运行最多等待 60 秒。领取后使用已有执行时限。 |

同一 PostgreSQL 库的所有 API 进程和执行器应使用相同的队列配置。达到配额时接口返回 `429` 并带 `Retry-After`。这些默认值是试用起点，实际容量要在 ECS 上测量。 [队列与重连验收](implementation-history/20-durable-runs.md#批次-4-统一受理与排队期限)

更新到批次 5 时，先用交付栈的 `init` 执行迁移 `0019_usage_and_tool_ledger`，再启动包含新代码的应用进程。按轮额度默认采用 `performance/profile.json` 的 50,000 Token、16 次模型尝试和单次输出 3,072 Token。 [批次 5 额度及审计](implementation-history/25-performance.md#批次-5-模型额度与业务工具审计)

## 验证

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
.\.venv\Scripts\python.exe scripts/verify_local.py
.\.venv\Scripts\python.exe scripts/verify_local.py --chat
```

真实联调会产生模型请求；报告保存为根目录 `.local/verification.json`。
当前为本地演示部署：已接入认证、资源归属、审批、事务幂等、PostgreSQL图检查点、后台Worker和SSE续读。订单规则及资金场景仍是合成演示，不对接真实支付；质量标签待人工复核，不能据工程检查通过宣称生产业务准确率。数据服务初始化见[第一步数据基础](implementation-history/01-data-foundation.md)，完整交付边界见[第二十七步部署与恢复](implementation-history/27-deployment-and-restore.md)。


## 本地镜像构建验证（2026-12-08）

```powershell
docker build --build-arg PIP_INDEX_URL=https://mirrors.aliyun.com/pypi/simple -t smart-cs-local-test .
docker build --build-arg PIP_INDEX_URL=https://mirrors.aliyun.com/pypi/simple -f Dockerfile.worker -t smart-cs-worker-test .
```

| 检查 | 结果 |
|---|---|
| 主镜像构建 | 成功（约 1.15 GB） |
| Worker 镜像构建 | 成功 |
| 主镜像 `prompt_manifest()` | 6 个 Prompt |
| 主镜像业务模块导入 | `smart_cs.api.main` / `agents.supervisor` / `delivery` 均通过 |
| Worker 镜像 `prompt_manifest()` | 6 个 Prompt |
| Worker 镜像导入 | `smart_cs.background.handlers` 通过 |

构建期通过 `PIP_INDEX_URL` build-arg 使用镜像源；Dockerfile 默认仍是 `https://pypi.org/simple`，不把镜像源写死。Docker 镜像需要能访问基础镜像仓库和 Python 包源。

## React 聊天界面

前端源码位于 `frontend/src`，使用 React、TypeScript 和 Vite，后端继续使用 FastAPI。
构建后的页面由 FastAPI 从 `frontend/dist` 提供，日常只需启动根目录 `start.py`，不需要额外运行前端开发服务。
首次安装或修改前端后，先在 `frontend` 执行 `npm ci`、`npm run build`。
开发时执行 `npm run dev`，开发服务会把 `/api` 和 `/health` 转发到 8000 端口。
聊天页支持连续对话、新建和搜索会话、Markdown 回复、复制、删除记录、发送反馈及失败重试。
第十步后，历史正文与图检查点保存在 PostgreSQL，页面从服务器同步本人会话；中断流程需显式恢复。旧版本会话继续发送时新建线程，见 [第十步实施记录](implementation-history/10-conversations.md)。
密钥只在根目录 `.env` 中使用，前端不包含模型密钥。
完整开发与验证说明见 `frontend/README.md`。

各角色可独立选择模型；修改 `.env` 后重启服务。完整规则与测试记录见 [模型配置](agent-models.md)。


## 真实 RAG 的索引准备（第十二步）

首次空知识库启动前，按 [第十二步实施记录](implementation-history/12-dense-retrieval.md) 配置本地模型、导入已下载的原始 PDF/HTML、显式发布，再运行 `python -m smart_cs.rag_cli index --activate`。已有资料的环境直接重建数据库切片索引，不能重复发布相同 public 原文件。服务启动只验证兼容的完整活动索引，不会退回随机向量。检索接口 `POST /api/knowledge/search` 需要登录。
