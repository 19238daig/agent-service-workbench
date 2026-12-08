# 第五步：运行依赖与基础设施能力检查

实施日期：2026-11-14。对应实施路线图第 05 步。

已启动并验证本项目的 PostgreSQL/Redis 核心 Compose 服务，检查 Windows Docker/WSL2 环境、本地模型资源和真实 Embedding/Reranker 协议。新增可重复执行的命令、分层健康接口和脱敏能力报告；没有根据聊天接口推断向量或重排支持。

## 本机实际结果

| 依赖 | 实测状态与能力 |
| --- | --- |
| Docker | Docker Desktop 4.92.0，Engine 29.8.0，Linux 引擎可访问 |
| WSL2 | `docker-desktop` 发行版存在，WSL 列表显示版本 2；本轮宿主检查通过 |
| PostgreSQL | 18.7，应用凭据连接后 `SELECT 1` 成功 |
| pgvector | 0.8.7，真实 vector 余弦距离运算通过；当前存储向量维度 1024 |
| Redis | PING、临时键 SET/GET/TTL 验证通过，探针只清理自己创建的键 |
| Embedding | 用户已有 `bge-m3-f16.gguf`，通过本机 Ollama 的 `/api/embed` 批量处理 2 个文本，得到 2 条 1024 维有限非零向量 |
| Reranker | 本机 `bge-reranker-v2-m3`，worker 报告 CUDA、torch 2.7.1+cu118；真实 `/rerank` 和 `/tokenize` 请求通过 |
| 索引匹配 | 模型摘要与现有 `public-after-sales-v2` 索引一致；索引仍为 10 份资料、453 个片段 |

重排冒烟示例中，退款相关文本得分约 0.797，无关天文文本约 0.000016。这个检查只证明接口可处理请求并给出合理排序，不是准确率、校准概率或完整检索质量评测。

本轮没有下载新的模型权重，也没有调用付费聊天模型。聊天模型仅报告角色别名、是否已配置凭据，健康状态为 `not_probed`。外部聊天模型的 Token 使用与真实问答验证仍可参考第四步记录。

## 运行结构与端口

| 进程/服务 | 地址 | 运行方式 |
| --- | --- | --- |
| PostgreSQL | `127.0.0.1:55432` | `smart-cs-foundation` Compose 服务，独立持久卷 |
| Redis | `127.0.0.1:56379` | 同一 Compose 项目，独立持久卷 |
| FastAPI + React | `127.0.0.1:8000` | Windows 根目录 `.venv` 中的 Python |
| BGE-M3 | `127.0.0.1:61535` | 已安装的 Ollama，项目专用模型目录与别名 |
| 重排/tokenizer | `127.0.0.1:61536` | 复用既有 GPU Python 环境，独立本地 worker |

根目录 `.env` 与 `.venv` 保持原位。配置模板修正 Redis 默认地址以对应项目的 56379 端口，不覆盖已有用户密钥或数据库密码。

Compose 的 `postgres`、`redis` 是默认核心服务；`app` 改为显式 `app` profile，Jaeger 仍为可选 `tracing` profile。因此普通核心服务启动不会额外占用本机 API 的 8000 端口。当前已验证的部署方式是 Windows 运行 API/GPU 模型、Docker 运行数据服务。现有 Windows 模型路径与回环接口不能直接当成 Linux 容器内的路径/地址，完整容器版 GPU/API 联通不在本步验收范围内，不能把可选 app 示例描述为已完成部署。

## 一键启动与能力报告

先保持 Docker Desktop 的 Linux 引擎运行，然后在项目根目录执行：

```powershell
cd E:\smart-cs-multi-agent
.\.venv\Scripts\python.exe -m smart_cs.infrastructure start --deep
```

该命令只对当前项目的 `postgres`、`redis` 执行 `compose up -d --wait --wait-timeout 45`，再按已有配置检查/启动本地模型 helper，并生成报告。不执行 `down -v`、清空 Redis、重置业务数据或重建全部知识索引。没有就绪时退出码为 1，不输出原始连接串或供应商错误正文。

日常双击原有 `启动智能客服.cmd` 仍然有效：已有 foundation 启动流程也已改为等待核心容器健康。独立依赖命令不替代数据库迁移和初始数据准备；新环境如尚未初始化，按已有 `foundation prepare --start-services` 流程准备，并在第六步进一步验收数据库契约。

只检查、不启动服务：

```powershell
.\.venv\Scripts\python.exe -m smart_cs.infrastructure check
.\.venv\Scripts\python.exe -m smart_cs.infrastructure check --deep
```

报告在 `.local/infrastructure/`：

- `connectivity-report.json`：宿主、容器、连接和已注册模型状态。
- `deep-report.json`：实际本地推理、向量维度、重排排序、tokenizer 和 Redis 写读/TTL。
- `latest.json`：最近一次命令的报告，失败也会更新，避免把旧成功当成当前状态。
- `last-error.json`：启动类错误的脱敏记录，仅在出错时生成。
- `http-verification.json`：存活、就绪、详情接口的只读验收结果。

报告记录检查时间、范围、必需/可选组件、状态、错误码和耗时。连接串、密码、密钥、Compose 原始环境及原始错误正文均不写入报告。模型资源检查只读取文件存在性、GGUF 头和重排配置/文件信息，不对 GB 级权重做整文件哈希；实际向量索引匹配使用当前 Ollama 模型摘要。

## 存活、就绪与深度能力分开

| 接口/命令 | 含义 |
| --- | --- |
| `GET /health/live` | API 进程能响应，不检查数据库或模型 |
| `GET /health` | 保留兼容字段 `chat_ready`，明确仅表示 API/图配置状态；上游模型健康仍为 `not_probed` |
| `GET /health/ready` | 轻量依赖检查，通过返回 200，必需依赖失败返回 503 |
| `GET /api/dependencies` | 本地演示模式下读取同一份轻量依赖详情，查看 `ready` 字段 |
| CLI `check --deep` | 真正调用本地向量/重排/tokenizer 和 Redis 临时键探针 |

HTTP 就绪检查不执行 Docker/WSL 命令、不启动服务、不做模型推理，也不调用聊天供应商。它检查 PostgreSQL、pgvector 运算、Redis PING、模型服务标识、模型注册及索引摘要；结果缓存 10 秒，返回原检查时间。向量维度在轻量报告中若未实测则保持 null；数据库索引维度会单独显示，不能冒充本次模型推理测得的维度。

`ready=true` 的范围始终是 `infrastructure_not_chat_provider_health`。连接、模型身份与索引配置就绪不代表外部聊天模型可用，更不代表回答正确或达到容量目标。Redis 缺失时基础聊天适配器可能退回进程内存，但完整基础设施就绪检查仍会失败，而不是把降级当成完整通过。

模型地址只允许带端口的本机 HTTP 回环地址，拒绝用户名密码、路径、查询参数和非本机主机。能力检测分别调用真实协议，不接受一个返回聊天 JSON 的 HTTP 服务作为 Embedding 能力证明。

## CI 与验收

最小 CI 已补入 Redis 服务，并在 PostgreSQL 迁移后执行：

```powershell
python -m smart_cs.infrastructure check --runtime-only --deep
```

CI 明确设置 `RAG_ENABLED=false`，因此只验证 PostgreSQL/pgvector 和 Redis 的实际运行能力；不运行宿主 Docker/WSL 命令，不需要本机 GPU、原始知识文件或模型密钥。模型协议的错误维度、错误身份、无效重排结果等由 MockTransport 测试覆盖，不能据此声称远端 CI 执行过真实 GPU 推理。CI 的 runtime-only 报告另存为 `runtime-deep-report.json`，与含宿主检查的报告分开。

新增专项检查覆盖：WSL UTF-16 输出、Compose 敏感字段裁剪、超时和错误脱敏、聊天 JSON 不等于 Embedding、错误维度、模型与索引摘要不符、错误重排服务、重排/tokenizer 请求、Redis 临时键清理、CLI 失败替换旧成功，以及 API 存活与就绪分离。

本机深度报告和 HTTP 验收均通过；后端全量回归结果保存在 `.local/checks/backend.json`，本步汇总在 `.local/infrastructure/phase-five-acceptance.json`。远端 GitHub Actions 尚未触发，不能把本机结果写成远端 CI 已通过。

参考协议：[Docker Compose up](https://docs.docker.com/reference/cli/docker/compose/up/)、[WSL 基础命令](https://learn.microsoft.com/en-us/windows/wsl/basic-commands)、[Ollama Embed](https://docs.ollama.com/api/embed)、[Redis PING](https://redis.io/docs/latest/commands/ping/)。
