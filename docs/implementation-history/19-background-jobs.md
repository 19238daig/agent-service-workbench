# 第19步：Linux Worker 与持久化后台任务

本步将文档解析入库、真实向量索引构建、离线检索评测迁入 Linux Celery Worker。FastAPI 只负责认证、接收文件、登记任务和查询状态；PostgreSQL 保存任务、进度、检查点和结果，独立 Redis 负责投递。四个业务 Agent 的职责和审批执行链保持现有协议。

## 运行方式

项目根目录仍为 `E:\smart-cs-multi-agent`，Python 环境与配置仍在根目录 `.venv`、`.env`。Worker 使用 Docker 内的 Linux Python 环境，不能在 Windows 上直接启动 Celery prefork。

已有数据库升级前，执行 `scripts/apply_jobs_schema.py` 会生成经过目录校验的 PostgreSQL 全量备份并核对旧数据和图检查点；该脚本只用于从0012升级本步。全新环境使用原有 foundation prepare 路径顺序迁移到 head。

```powershell
cd E:\smart-cs-multi-agent
.\.venv\Scripts\python.exe scripts\apply_jobs_schema.py
.\.venv\Scripts\python.exe scripts\configure_jobs.py
docker compose --profile jobs build worker job-dispatcher
docker compose --profile jobs up -d job-redis worker job-dispatcher
```

`configure_jobs.py` 生成专用数据库账号并将配置保存在根 `.env`，不输出凭据。完成首次镜像构建后，`JOB_WORKER_AUTO_START=true` 使原双击启动入口自动拉起已有镜像；自动启动不下载依赖或构建镜像。Worker 暂时不可用时 API 继续运行，新任务保存在数据库等待投递。

首次构建遇到下载缓慢时，可在当前PowerShell设置 `$env:WORKER_PIP_INDEX_URL='https://pypi.tuna.tsinghua.edu.cn/simple'` 后重新执行build。本机验收使用了该公开镜像源；版本仍由根 `requirements.lock.txt` 约束，未切换包版本。

```powershell
docker compose --profile jobs ps worker job-dispatcher job-redis
docker compose --profile jobs logs --tail 40 worker job-dispatcher
.\.venv\Scripts\python.exe scripts\verify_jobs.py
.\.venv\Scripts\python.exe scripts\check_backend.py --isolated-modules
```

离线队列使用 `127.0.0.1:56380` 的专用 Redis，启用 AOF 和 noeviction；现有56379缓存服务继续按原配置运行。Worker通过 `host.docker.internal:61535` 访问宿主机的本地BGE-M3，不复制或下载模型权重。该主机名仅在显式启用的 Linux Worker 容器内允许，普通API的模型地址校验仍限制为回环HTTP。

## 实际数据流

```mermaid
flowchart LR
    A[管理员上传PDF / HTML等原文件] --> B[不可变文件快照与SHA256]
    B --> C[FastAPI登记任务]
    C --> D[(PostgreSQL任务 / 事件 / 检查点 / 结果)]
    D --> E[独立Outbox Dispatcher]
    E --> F[(专用Redis队列)]
    F --> G[Linux Celery Worker]
    G --> H[解析清洗切片与入库]
    G --> I[本地BGE-M3向量化与暂存索引]
    G --> J[冻结验证集检索评测]
    H --> D
    I --> D
    J --> D
    D --> K[管理员查询进度和结果]
```

队列消息只包含服务器生成的 `job_id`。Worker从数据库读取并校验类型化参数、参数哈希和管理员权限，不能通过消息指定任意函数、命令、URL或服务器文件路径。

## 接口与使用

访问 `http://127.0.0.1:8000/docs` 的“后台任务”分组。先使用已有登录接口取得管理员Bearer令牌并授权；这些接口同时要求数据库中管理员账号仍然启用。普通客户、客服和匿名请求不能创建后台知识任务。每位管理员只查询自己提交的任务。

| 接口 | 用途 |
| --- | --- |
| `POST /api/admin/job-artifacts?filename=source.pdf` | 请求体直接发送文件字节，返回SHA256、扩展名和字节数 |
| `POST /api/admin/jobs` | 返回202，登记或复用同一幂等键的任务 |
| `GET /api/admin/jobs` | 当前管理员最近100个任务 |
| `GET /api/admin/jobs/{id}` | 状态、阶段、完成量、总量、执行次数、投递次数和结果 |
| `GET /api/admin/jobs/{id}/events?after=0` | 按版本分页读取任务事件，每页最多100条 |
| `POST /api/admin/jobs/{id}/cancel` | 取消排队任务，或要求运行任务在安全边界停止 |
| `POST /api/admin/jobs/{id}/retry` | 用原`payload_hash`申请重试失败任务，不重置执行次数 |

文件支持文本PDF、HTML/HTM、Markdown和TXT，单文件最多25MiB。上传不执行解析；扫描PDF的OCR不在本步范围。原文件存储在 `.local/background-jobs/inputs/<sha256>/source.<ext>`；入库后继续使用已有 `data/knowledge-imports/blobs` 不可变快照和数据库切片定位。

任务请求统一格式：

```json
{"idempotency_key":"index-20261115-v1","work":{"kind":"index"}}
```

```json
{"idempotency_key":"validation-20261115-v1","work":{"kind":"retrieval_evaluation","split":"validation"}}
```

入库请求在 `work` 中使用 `kind=ingest`、上传返回的 `artifact_sha256` 和 `extension`、原有 `DocumentSpec` 格式的 `document`、可选 `options` 及 `publish`。`publish` 默认false；私有文档必须指定真实owner。Worker强制以上传SHA256校验实际读取内容。`options.chunker` 可使用 `structural` 或原有本地BGE语义切分。

`index`任务仅构建和校验待验收版本，不接受`activate`参数。发布文档也不自动替换聊天使用的索引；切换继续使用原有受控运维流程。原索引ID和向量始终保留。

评测仅允许 `train` 或 `validation`，正式 `test` 不开放为常规调参任务。提交时绑定活动索引ID和数据集清单哈希，执行时验证完整冻结数据、来源原件与业务契约。每题结果写入数据库检查点，重试跳过已完成样本；活动索引或冻结资产变化会停止任务，要求提交新任务。报告是原有开发候选标签的纯向量检索诊断，不是人工金标准问答准确率，不调用聊天模型和重排器，也不把题目或标签导入知识库。

## 重试、幂等与中断语义

- 状态为 `queued → running → succeeded`；暂时性故障进入`retry_wait`，参数或权限等问题进入`failed`。取消使用`cancel_requested/cancelled`。
- 每个任务最多执行3次，自动重试退避按已执行次数递增；人工重试保持原参数及剩余预算。同一管理员的相同幂等键只能对应同一组参数，换参数返回409。
- Dispatcher先在数据库记录投递尝试，再向Redis发送ID。投递失败、进程退出或Redis数据丢失后，数据库中未完成任务仍会重新投递。任务状态不依赖Celery结果缓存。
- Worker持有任务级PostgreSQL会话锁，重复投递无法并行执行同一任务。每次领取生成执行令牌，5秒心跳、30秒租期。进程消失后锁释放，租期到达后可重新领取。
- 业务事务绑定持锁连接；提交前校验连接PID、执行令牌、取消状态和管理员权限。失去连接、权限或执行权时回滚。入库继续使用唯一回执，索引继续使用确定性ID，提交后崩溃重试复用已提交结果。
- 向量化按8条一批更新进度并检查取消；离线评测每题保存检查点。入库显示解析和已提交阶段。单次软/硬时间上限为840/900秒，Redis可见性超时960秒。
- 索引事务提交前中断会重新计算向量；已提交的确定性索引直接复用。逐题续跑目前用于离线评测，未宣称实现向量化的逐批检查点。
- 取消不会撤回已经提交的文档或索引。已记录的提交回执保留在结果中；提交与回执记录之间发生进程崩溃时，重试通过原有幂等入库/索引回执对账。外部OCR、长文件分片检查点和更大任务预算需另行设计，本步未宣称覆盖。

Celery和Redis提供至少一次投递，数据库约束、会话锁和现有入库幂等机制共同保护实际效果。相关官方语义参考 [Celery任务确认与重投](https://docs.celeryq.dev/en/stable/userguide/tasks.html) 和 [Redis可见性超时](https://docs.celeryq.dev/en/stable/getting-started/backends-and-brokers/redis.html)。

Worker专用数据库角色不能读取密码哈希或认证会话，不能修改订单、工单、审批与动作执行表，不能更新活动索引标记；管理员权限通过窄范围的数据库函数复核。Worker容器仅收到任务数据库、队列和本地模型配置，不读取根 `.env` 或聊天模型密钥。数据库任务表与事件表只在此项目内使用，不面向外部开放Redis。

## 验证与产物

- 数据库迁移、备份及原数据保持检查：`.local/jobs/live-upgrade.json`。
- 隔离PostgreSQL专项：`scripts/verify_jobs.py`，覆盖权限、幂等、投递故障、并发去重、重试预算、进程失效、连接失效、提交前撤权/取消、入库提交后重试、评测检查点恢复和HTTP契约。
- 真实Linux验收：`scripts/accept_jobs_live.py`。使用已归档的司法部PDF和政府网HTML真实原件，明确创建管理员私有验收文档和一个待验收索引；中途强制结束Worker再恢复，执行验证集检索任务，经真实Redis重复投递并核对原数据保持。脚本会增加这些明确标识的验收记录，请勿把它作为无副作用健康检查。
- 后端全量检查：`.local/checks/backend.json`；逐模块日志在该报告指向的目录。
- 本步最终结果：`.local/jobs/final-acceptance.json`；实际文档数、向量数、重启次数和评测结果以报告为准。

本步新增管理员后台API；React知识管理、上传和任务进度页面按第21步完成。聊天run的持久执行与SSE断线续读按第20步继续，不由这些文档任务替代。

### 本机实测（2026-11-15）

- PostgreSQL专项18项全部通过，使用受限角色及可清理的隔离schema，原public数据未变。
- 后端312项检查通过（276项通过、36项环境条件跳过），逐模块执行日志已保留。
- 司法部真实PDF产生305个切片，政府网真实HTML产生94个切片；两者明确标识为管理员私有验收资料，PDF发布、HTML保留草稿。
- 新增一个12文档/852向量的非活动索引。原5个索引及1,963个向量逐行哈希保持，当前聊天继续使用原11文档/547向量的活动版本。
- 真正强制结束Linux Worker一次，建索引任务第2次执行完成；相同已完成任务通过真实Redis再次投递两次，执行次数、文档和结果未增加。
- 冻结validation中5条检索候选完成，4条可回答候选的平均证据Recall@5为0.875；人工金标准为0，不能据此宣称问答准确率。
- 原订单、工单、审批、执行回执、会话、知识原件、评测标签及图检查点均核对保持；新增量明确记录在验收报告中。
