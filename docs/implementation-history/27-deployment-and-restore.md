# 第27步：交付级回归、备份恢复与新环境演练

本步完成本机工程交付验收，保留现有服务及数据；没有发布到公网，也没有触发远程GitHub Actions。第26步的候选标签、办理完成率和人工复核边界继续保留，工程验收不等于生产质量认证。

## 实际验证

| 验证 | 结果及范围 |
| --- | --- |
| 全量后端 | 422项，359通过、63跳过；逐模块独立进程，全部模块通过。跳过项保留原因，不计通过 |
| 新增交付边界 | 5项通过：空目录账号创建、SQL提交后中断恢复、精确Origin、本地容器模型地址、恢复路径及哈希保护 |
| 真实PostgreSQL | 17模块290项全部通过，无跳过；认证改动后再定向复验15项通过，不重复算成新增独立案例 |
| 前端 | React构建及32项浏览器回归通过；另有真实API下customer/support/admin三种角色工作台浏览器验证 |
| 数据库升级 | 新空库升到0015；另建隔离库从0014带数据升级0015，旧记录保留；Alembic无模型漂移 |
| 恢复 | 原库33张表、27,697行及检查点/向量的摘要一致；恢复到新数据库，原库未覆盖 |
| 文件 | 110个文件逐个哈希验证，包含data及持久化任务输入/结果；实际HTML引用与PDF下载哈希一致 |
| 真实模型 | 恢复环境完成一次带引用的真实RAG回答；重启后历史与SSE事件可读取，无额外模型调用 |
| Worker | 独立队列及受限数据库账号完成真实结构化草稿入库；重复提交返回同一任务，未发布也未切换索引 |
| 再次全新安装 | 第二组空卷、空数据库按同一流程启动，四账号创建及鉴权可用，无手工修补；之后停止容器，卷保留 |
| 镜像 | 非root UID10001、React静态资源可用，模型密钥、根.env、原始PDF/HTML/上传附件不在镜像内 |

全量后端的SQLite跳过项与真实PostgreSQL专项是不同执行环境，不能把重复运行包装成更多独立业务案例。故障专项包含提交后进程退出再读同一回执、并发只提交一次、过期执行令牌、取消与恢复、SSE事件重放、权限变化和审批失效；这些使用明确的程序契约夹具，不等于真实大模型业务成功率。

## 代码改动

- `.github/workflows/checks.yml`分为backend、frontend、delivery。增加全量独立进程检查、17模块真实PG专项、迁移、镜像检查、空库启动、备份恢复、Worker及重启验证。默认不需要模型密钥；仅上传允许的JSON摘要，不上传.env、账号、备份和原始附件。远端尚未执行。
- `Dockerfile`构建React与Python包，包含业务范围配置、非root运行、存活检查和独立容器入口。容器启动不隐式迁移、播种或尝试启动Windows模型进程。
- `deploy/compose.delivery.yml`提供隔离PostgreSQL/pgvector、Redis、任务Redis、API、初始化器、Worker与Dispatcher。数据和状态使用命名卷；端口只绑定127.0.0.1。
- `smart_cs.delivery`提供显式初始化、受限Worker授权和校验后的原文件恢复。模型服务只允许原来的本地地址；Linux容器额外允许明确的host.docker.internal，不放开任意远程模型地址。
- `APP_ORIGINS`支持精确来源列表，供非默认端口使用；拒绝通配符、带密码的URL、路径和查询参数。用户输入的Host不能自动授予浏览器来源权限。
- 账号bootstrap会先创建私密目录，先保存可恢复的密码意图，再提交SQL；中断后校验已提交凭据并继续，不覆盖原有账号或泄露密码。

未修改角色模型、Agent提示、检索阈值或原评测标签。第26步没有完成的多Agent办理案例仍然是已知质量问题，本步未通过换题、重跑挑选或替换历史报告消除它们。

## 查看证据

主验收：`.local/delivery/final-acceptance.json`；可读报告：`.local/delivery/delivery-report.md`。

原始证据包括`backend-final.json`、`postgres/summary.json`、`delivery-tests-final.log`、`frontend-tests.log`、`browser-live.json`、`migration.json`、`clean-install.json`、`image-audit.json`、`restore-database.json`、`citation-files.json`、`live-verification.json`、`worker-job-result.json`和`source-security.json`。`release-manifest.json`记录交付源码、构建资源、镜像及报告哈希。

备份在`.local/delivery/backup/`：

- `database.dump`：事务一致的PostgreSQL自定义格式，包含业务、账号哈希、审批、回执、知识、向量及图检查点；不包含模型.env。
- `attachments.tar`：data原件和持久化任务输入/结果。
- `manifest.json`：数据库摘要、文件清单及SHA256。
- `manifest.initial.json`与`attachments.initial.tar`：初版仅data的文件归档，保留以说明任务附件补全修订；数据库dump未改写。

备份含私有数据和账号哈希，已限制本机文件访问；不属于可公开的简历材料。Redis缓存不恢复，任务状态以PostgreSQL为准。恢复后先关闭自动执行，复核待处理运行及后台任务后再启用，防止未审阅的旧任务自动请求模型或执行外部动作。

## 新电脑或全新项目目录

安装Python3.12、Node、Docker/Compose，按根目录固定依赖重建环境，不能搬运原电脑.venv：

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.lock.txt
.\.venv\Scripts\python.exe -m pip install --no-deps -e .
# 已有.env时保留它；新目录才复制模板并填写模型配置。
.\.venv\Scripts\python.exe scripts/prepare_delivery.py
docker compose --project-directory . --env-file .local/delivery/environment.env -f deploy/compose.delivery.yml -p smart-cs-delivery build app worker
docker compose --project-directory . --env-file .local/delivery/environment.env -f deploy/compose.delivery.yml -p smart-cs-delivery up -d --wait postgres redis job-redis
.\.venv\Scripts\python.exe scripts/delivery_drill.py image-audit
.\.venv\Scripts\python.exe scripts/delivery_drill.py fresh
```

首次使用默认API为18000、数据库为65432；原项目8000和55432保持独立。`fresh-accounts.json`为私密账号文件，直接在本地查看，不在命令行或聊天中输出密码。

空库只播种合成演示业务和基础资料，默认RAG关闭。需要完整RAG时，接入本机BGE服务并按第11–12步导入有来源的PDF/HTML、发布和构建兼容索引；或使用经过验证的完整备份恢复。不要将新环境空库启动通过描述为已自带原电脑全部知识和向量。

## 复现备份与恢复演练

在已经完成fresh的独立环境执行：

```powershell
# 本机当前运行中的原项目作为来源；不会覆盖来源库。
.\.venv\Scripts\python.exe scripts/delivery_drill.py backup --source-live
# 没有本机原项目的CI使用 backup，不加--source-live，备份独立演练库。
.\.venv\Scripts\python.exe scripts/delivery_drill.py restore
```

恢复固定创建独立项目内的新数据库`smart_cs_delivery_restored`。目标已存在时拒绝覆盖；需要再次演练，应先另存本次证据并准备新的隔离环境，不能通过删除旧目标掩盖失败。

此电脑已完成上述演练，直接重发backup/restore会被保护规则拒绝；查看现有报告即可。备份归档必须保持数据库与文件清单配套，不能只恢复向量或只复制PDF。

恢复后复核确认没有queued/running运行及后台任务，再执行实际Worker与重启检查：

```powershell
.\.venv\Scripts\python.exe scripts/verify_delivery_live.py
# 明确要求真实模型问答时加--with-models，会调用已配置网关。
# 若已存在live-run-started.json，仅明确--reuse-run复核已有输出，不能静默重放。
```

关闭独立演练服务并保留卷、备份与报告：

```powershell
docker compose --project-directory . --env-file .local/delivery/environment.env -f deploy/compose.delivery.yml -p smart-cs-delivery --profile jobs down
```

不要加`-v`或操作原`smart-cs-foundation`项目。恢复与启动脚本不会删除原数据库。

## 本步发现及处理

初次账号bootstrap发现`.local/auth`目录不存在时，SQL提交后无法写密码文件；已修复写入顺序，并增加实际SQL提交后中断恢复测试。在第一组演练库中恢复该测试账号后，又以第二组真正空卷验证无需修补即可启动。所有处理发生在独立数据库。

演练脚本曾把API包装字段当作内部字段读取，修正后复用已完成的真实模型运行，没有重复付费请求。一次Docker Hub元数据请求EOF保留失败日志后重试构建；没有改动依赖版本。初版备份漏列任务输入/结果文件，在验收前补全并验证恢复，保留初版归档。

交付门槛：本地安装、恢复、权限与故障契约通过。生产业务质量门槛仍未通过：人工标签尚待复核，当前项目仍限制为local_demo，真实工单办理完成率存在第26步记录的失败。下一步28整理演示与简历时必须保留这些边界。
