# 无私有数据的部署

1. 安装根目录锁定的 Python 依赖，并执行 `pip install -e . --no-deps`。
2. 从 `.env.example` 创建根目录 `.env`，填写自己的模型服务配置。
3. 执行 `python scripts/prepare_delivery.py`，在 `.local/delivery/environment.env` 生成独立的本地部署凭据。
4. 后续命令统一使用：

```powershell
docker compose --project-directory . --env-file .local/delivery/environment.env -f deploy/compose.delivery.yml build app
docker compose --project-directory . --env-file .local/delivery/environment.env -f deploy/compose.delivery.yml up -d --wait postgres redis job-redis
docker compose --project-directory . --env-file .local/delivery/environment.env -f deploy/compose.delivery.yml run --rm init
docker compose --project-directory . --env-file .local/delivery/environment.env -f deploy/compose.delivery.yml run --rm app python scripts/manage_accounts.py bootstrap
docker compose --project-directory . --env-file .local/delivery/environment.env -f deploy/compose.delivery.yml up -d app
```

页面默认位于 `http://127.0.0.1:18000/`。账号生成结果按脚本提示在持久化的本地卷中查看。镜像和初始化流程不包含数据集；`data` 卷初始为空。需要自行录入业务资料、导入有权使用的 PDF/HTML 并构建检索索引，才可演示真实知识问答和工单业务。

## 更新现有部署

备份 PostgreSQL 和部署环境文件后，准备部署使用的应用镜像。沿用同一个 Compose 项目、配置文件和持久卷。先用新镜像执行 `init`，再更新 `app`。

```powershell
$delivery = @('--project-directory', '.', '--env-file', '.local/delivery/environment.env', '-f', 'deploy/compose.delivery.yml')
docker compose @delivery build app
docker compose @delivery run --rm --no-deps --pull never init
docker compose @delivery up -d --no-deps --no-build --pull never --wait app
docker compose @delivery ps
Invoke-RestMethod 'http://127.0.0.1:18000/health'
```

当前 Alembic 迁移头为 `0019_usage_and_tool_ledger`。迁移 `0017_agent_memory` 增加记忆账本，`0018_session_task_protocol` 增加会话协议字段，`0019_usage_and_tool_ledger` 增加模型额度与工具审计表。

灰度时可设置 `NEW_SESSION_TASK_PROTOCOL=finite-tasks-v1`，让后续新会话使用旧协议。容器部署需要通过服务环境变量传入该配置。已有 v2 会话由同时支持两种协议的应用继续处理。涉及写入的回退应保留工单回执与审计记录，恢复数据库前先核对备份时间和之后的写入进度。

## 公网试用

反向代理以 HTTPS 接入，转发到部署主机的 `127.0.0.1:18000`。设置下列 Compose 环境变量，替换示例域名并填入实际可信代理地址。Origin 只填写协议与主机名，使用非标准 HTTPS 端口时也要填写端口。

```dotenv
DELIVERY_APP_MODE=pilot
DELIVERY_APP_ORIGINS=https://support.example.com
DELIVERY_AUTH_COOKIE_SECURE=true
DELIVERY_FORWARDED_ALLOW_IPS=<trusted-proxy-ip>
```

公网安全组按反向代理的实际需求开放 HTTP 和 HTTPS，应用端口、数据库与 Redis 保持私有。用该域名从外部网络访问，验证登录、查询与 SSE 聊天。可用 `python scripts/manage_accounts.py create --role customer --login visitor01` 在应用容器内部生成独立试用账号，按命令输出的位置私下读取初始密码。

原项目的全量回归、备份恢复演练和评测脚本保留在 scripts 中，其中涉及固定候选集、订单场景或知识资料的流程需要另外准备本地数据；本源码仓库的 CI 运行不依赖这些私有文件的契约检查和前端构建。

模型权重、凭据、数据库卷、备份、用户文件和评测结果应存放于源码之外或被忽略的本地目录。用自己的业务规则及授权数据完成验收。
