# 第七步：登录、角色和资源归属

本阶段将在线接口的身份来源改为后端验证的账号会话。React 已增加登录页和退出入口；订单、工单、会话、运行记录、知识原文件及检索上下文均应用权限校验。

## 使用方式

打开 <http://127.0.0.1:8000/>。本机首次生成的四个账号及随机密码保存在：

```text
E:\smart-cs-multi-agent\.local\auth\bootstrap-accounts.json
```

使用文件中的 `login_name` 和 `password` 登录。账号为 `admin`、`support`、`customer-a`、`customer-b`，对应管理员、客服、用户 A、用户 B。密码不写入源码、README、聊天或日志；该文件由 `.gitignore` 排除，Windows 文件 ACL 仅授予当前用户和 SYSTEM 访问。可用记事本查看，勿将其加入截图或提交仓库。

这些账号使用新用户 ID，不继承旧版匿名工作区或合成用户的订单、工单和聊天记录，因此初次登录历史为空。既有 20 个合成用户、200 个合成订单、500 个合成工单以及先前运行产生的业务记录均保留；演示数据不能靠请求中的 `user_id` 冒领。

新环境先依 README 初始化数据库和构建前端，然后执行：

```powershell
.\.venv\Scripts\python.exe scripts/manage_accounts.py bootstrap
```

重复执行保留原密码。运维命令只在本机终端使用，无公开的自助提权或注册接口：

```powershell
.\.venv\Scripts\python.exe scripts/manage_accounts.py create --login new-customer --display-name 新用户
.\.venv\Scripts\python.exe scripts/manage_accounts.py create --login new-support --role support
.\.venv\Scripts\python.exe scripts/manage_accounts.py reset --login customer-a
.\.venv\Scripts\python.exe scripts/manage_accounts.py disable --login customer-b
```

创建、重置使用随机强密码，并输出凭据文件的位置，不在终端输出密码。重置和停用会撤销该账号已有会话。重置密码也会重新启用账号。创建支持 `customer/support/admin`，调用者必须拥有本机项目和数据库的运维权限。

## 认证机制

采用随机、不透明的服务端会话，未使用 JWT。访问令牌和刷新令牌均由 `secrets.token_urlsafe(48)` 生成，数据库仅保存 SHA-256 摘要。不存在客户端指定的签名算法或从未经验证的 JWT 中读取身份的路径。

| 项目 | 行为 |
| --- | --- |
| 密码 | 每个密码使用独立 16 字节盐，scrypt：N=131072、r=8、p=1；异步线程执行，单进程最多两项并行密码验证 |
| Access Token | 15 分钟；React 仅在内存持有，通过 `Authorization: Bearer …` 发送 |
| Refresh Token | 服务端绝对有效期 7 天；HttpOnly、SameSite=Strict Cookie；路径 `/api/auth` |
| 刷新 | CSRF 随机值与会话摘要绑定；`X-CSRF-Token` + 可信 Origin 校验；原子轮换，旧刷新令牌不可重放，旧访问令牌失效 |
| 退出 | 撤销当前服务端会话并清理 Cookie；后续请求不能继续使用旧令牌 |
| 停用/角色变更 | 每次请求重新读取账号状态和角色，无需等待令牌自然到期 |
| 登录限流 | PostgreSQL/SQLite 原子 UPSERT；每个账号名 10 次/5 分钟、每个真实连接 IP 30 次/5 分钟；不信任客户端 `X-Forwarded-For` |
| 错误与缓存 | 错误使用统一错误码，不回显密码；`/api/*` 返回 `Cache-Control: no-store`，401 携带 Bearer 认证提示 |

刷新接口允许没有 Origin 的本机非浏览器客户端，但仍要求有效刷新 Cookie 和会话绑定的 CSRF 请求头。Cookie 不作为业务数据接口的认证凭据。URL 参数、`X-User-ID`、`X-Role`、请求 JSON 和模型输出均不能替代 Bearer 身份。

本地 HTTP 使用 `AUTH_COOKIE_SECURE=false`，沿用固定的 localhost/127.0.0.1 CORS 白名单。当前仍只面向本地演示；HTTPS 部署时应开启 Secure Cookie 并配置正式可信域名、代理和访问策略。

密码参数参考 [OWASP Password Storage Cheat Sheet](https://cheatsheetseries.owasp.org/cheatsheets/Password_Storage_Cheat_Sheet.html)，会话设计参考 [OWASP Session Management Cheat Sheet](https://cheatsheetseries.owasp.org/cheatsheets/Session_Management_Cheat_Sheet.html)。

## 权限矩阵

| 能力 | 用户 | 客服 | 管理员 |
| --- | --- | --- | --- |
| 聊天、本人会话/历史/运行记录 | 本人 | 本人 | 本人 |
| 订单、工单和只读订单工具 | 本人 | 本人 | 本人 |
| 已发布 public 知识 | 可读 | 可读 | 可读 |
| 已发布 support 知识 | 不可读 | 可读 | 可读 |
| 已发布 admin 知识 | 不可读 | 不可读 | 可读 |
| private 知识 | 仅 owner_id 本人 | 仅 owner_id 本人 | 仅 owner_id 本人 |
| 数据基础统计、演示用户清单、依赖详情、全局指标 | 不可读 | 不可读 | 可读 |
| 直接调用原示例写工具 | 禁止 | 禁止 | 禁止 |

管理员没有任意浏览私人会话或私人文件的特权。当前尚无组织、工单分派表，因此客服的业务记录范围也保守限定为本人；后续分派与组织范围需使用显式授权表扩展，不能通过传入其他人的 ID 实现。

知识的目录、原文件和 BGE/pgvector 检索共用同一可见范围策略。向量检索在 SQL 的 WHERE 中过滤权限，再排序和截取 top-k，避免把无权查看的片段交给生成模型；词项后备适配器只装载公开文档。`public` 表示所有登录账号可读，本地文件接口仍要求登录。

PDF 保留 sandbox/nosniff；HTML 原文件作为惰性文本提供。前端引用原文改为带 Bearer 的 fetch，再打开 Blob URL，令牌不会进入文件 URL。

## API 与代码位置

| 接口 | 说明 |
| --- | --- |
| `POST /api/auth/login` | JSON：`login_name`、`password`；返回访问令牌和用户资料，设置刷新/CSRF Cookie |
| `POST /api/auth/refresh` | 刷新 Cookie + `X-CSRF-Token`，轮换令牌 |
| `POST /api/auth/logout` | Bearer；撤销当前登录会话 |
| `GET /api/auth/me` | Bearer；当前用户 ID、显示名、角色 |
| `GET /api/sessions` | 本人最近的 100 个服务端会话 |
| `POST /api/chat`、`POST /api/chat/stream` | Bearer；JSON：`message`、可选 `session_id`；兼容保留的 `user_id` 已废弃并忽略 |
| 历史、运行、订单、工单、知识、工具接口 | 均要求 Bearer，并执行归属/角色校验；身份 query 参数不生效 |

FastAPI `/docs` 中使用 Authorize 输入访问令牌。程序接入时先登录，在内存中保存访问令牌；不要将真实令牌放入命令行、URL 或版本库。

新增 `auth_credentials`、`auth_sessions`、`auth_login_attempts` 三张表；`knowledge_documents` 增加 `access_scope`、`owner_id` 及范围/归属约束。迁移版本为 `0005_auth_identity`，原文档保持 public，原有索引无需重建。

- `src/smart_cs/services/auth.py`：密码、限流、会话验证与轮换。
- `src/smart_cs/api/auth.py`、`api/dependencies.py`：认证接口、服务端主体和管理员依赖。
- `services/access.py`、`services/sessions.py`：知识范围与会话归属。
- `frontend/src/auth.ts`、`AuthGate.tsx`：内存令牌、刷新、登录和退出。
- `tests/test_auth.py`：真实认证的直接 API 验证，不覆盖身份依赖。

旧版离线 Fake 模型测试使用仅存在于 `tests/legacy_identity.py` 的显式依赖覆盖；生产代码不存在环境变量关闭认证的入口。

## 验收与恢复记录

```powershell
.\.venv\Scripts\python.exe scripts/check_backend.py
.\.venv\Scripts\python.exe scripts/verify_core_schema.py
.\.venv\Scripts\python.exe scripts/verify_auth.py
Set-Location frontend
npm run build
npm run test:e2e
node verify-auth-browser.mjs
```

最后一条调用本机配置的真实模型，并生成截图和账号隔离报告。验证凭据从本机受保护文件读取，不输出密码或令牌。其他 HTTP 联调脚本已接入同一本机认证帮助模块，只向固定的本机 8000 端口发送凭据。

当前后端回归为 102 项、前端浏览器回归为 13 项。真实 PostgreSQL 认证套件另覆盖 13 项，包括并发刷新仅一次成功、模型伪造用户/关联他人订单、受限向量候选在 top-k 前过滤。最终结果以 `.local/checks/backend.json`、`.local/auth/postgresql-verification.json` 和 `.local/auth/live-browser-verification.json` 为准。GitHub Actions 已加入认证验证，但未在远端运行。

本次实施过程中，一次隔离测试的清理受 PostgreSQL search_path 回退影响，误删了 public 中的业务表。已停止脚本和服务，使用第六步校验过的备份恢复，再重建第六步新增的固定会话样例。恢复后所有表的计数和行摘要与第六步存档完全一致，随后才执行认证迁移。恢复证据保存在 `.local/auth/recovery.json`；这次恢复覆盖的是第六步验收时的完整项目状态。

修复后，隔离连接通过 `schema_translate_map` 显式限定 ORM/Core 表名；真实认证测试使用只拥有临时 schema 的独立数据库角色，并先验证其不具备 public 写入权限。测试结束再次对比 public 各表摘要，清理只针对本次创建的明确 schema 和角色。

认证迁移前的有效备份：

```text
.local/backups/pre-step-seven-20261114T055518Z/database.dump
SHA-256: bcb85c4f1ab6aeb28ce2f263ae094a658a9990f613e207918e5ba44df2b84b1e
```

备份目录校验、原有行保留和公开范围默认值记录在 `.local/auth/live-upgrade.json`。备份可能包含私密业务数据，不应提交或公开。

## 本阶段边界

已绑定在线会话的服务端 owner；消息历史仍使用现有 Redis/内存实现，浏览器缓存按用户 ID 分区，退出后清除当前账号缓存并中止前端请求。旧匿名缓存不自动迁移。数据库消息事实来源和 PostgreSQL 图检查点按第十步接入。

直接 HTTP 写工具已关闭，现有工单 Agent 保留已验证身份下的本人建单/查询演示。动作审批、确认、幂等执行和执行前合规将在第十四至十七步完善；本阶段不宣称这些能力已经完成。前端还固定当前账号身份，若另一标签页替换了刷新 Cookie，刷新时会退回登录页，不会把其他账号令牌绑定到原工作区。退出会撤销后续请求权限，不承诺回滚已提交的业务操作。账号 MFA、找回密码邮件、自助注册、组织分派界面及互联网部署也不在本阶段范围。
