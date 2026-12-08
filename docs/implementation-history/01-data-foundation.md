# 第一阶段：业务、数据集与数据库基础

本阶段落实用户要求的“训练集、测试集、数据库等基础”，覆盖实施方案前期数据与持久化任务，不表示全部 28 步完成。

后续更新：当前主服务已启用公开 PDF/HTML 的本地 BGE 检索，下面的词项检索描述保留为第一阶段历史基线。当前来源和启动方法以 [第二步交付说明](02-public-rag.md) 为准。

第五步进一步明确了运行方式：当前验收为 Windows API/本地 GPU worker 加 Docker 数据服务；Compose 的 app 为可选 profile，不能直接把 Windows 模型配置当作已完成的容器部署。依赖能力和现行健康检查见 [第五步实施记录](05-infrastructure.md)。

## 已提供

- 电商售后业务边界、角色/状态契约，见 `business-scope.md`。
- 10 类意图的 350/50/100 训练/验证/测试样本，RAG 的 72/24/24 样本及 50 条挑战案例，共 670 条合成标注；12 份版本化演示知识。
- 独立 PostgreSQL + pgvector、Redis Compose 服务、异步 SQLAlchemy 仓储与 Alembic 迁移；默认本机端口 55432、56379，避免占用已有数据库。
- 20 个合成用户、200 个合成订单、500 张合成工单及对应事件；种子重复执行不重置已有业务状态。
- 聊天 API 的工单 Agent 注入数据库仓储，创建与事件同事务，查询按工作区过滤；独立离线图保留内存测试适配器。
- 已发布知识从数据库加载；中文字符词项 BM25 基线取代在线随机向量，明确标识 `lexical_bootstrap_bm25`。
- 数据校验与监督意图分类基线脚本，训练模型与当前四 Agent 模型分开。

## 初始化与日常使用

```powershell
cd E:\smart-cs-multi-agent
.\.venv\Scripts\python.exe -m smart_cs.foundation configure
.\.venv\Scripts\python.exe -m smart_cs.foundation prepare --start-services
.\.venv\Scripts\python.exe -m smart_cs.foundation status
.\.venv\Scripts\python.exe scripts/train_intent_baseline.py
```

配置只增加缺失的数据库键，根目录 `.env/.venv` 保持原位；模型密钥不进入前端和数据文件。先启动 Docker Desktop，再双击既有“启动智能客服.cmd”；CLI 会检查数据服务、迁移和种子，已存在记录保留。若要运行容器版 API，使用同一 Compose 项目启动 app。

只读本地演示接口：

- `GET /api/foundation`：数据库、pgvector、样本计数、数据来源与检索模式。
- `GET /api/demo/users`：合成种子用户。
- `GET /api/orders?user_id=demo-user-001`：该工作区的种子订单。
- `GET /api/tickets?user_id=demo-user-001`：该工作区的工单。
- `GET /api/tickets/{ticket_id}?user_id=...`：当前工作区可见的工单详情。

Swagger 位于 `/docs`，聊天仍位于 `/`。这些接口明确是 local_demo，工作区 ID 可以由客户端声明，不构成身份认证；APP_MODE 非 local_demo 时相关入口拒绝服务，不能直接公开部署。

## 数据与测试

离线测试显式使用临时 SQLite，不能意外连接 `.env` 中的运行数据库。真实 PostgreSQL 集成验证通过单独验证脚本，在独立测试 Schema 中执行迁移和数据校验，再检查跨连接持久化。

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
.\.venv\Scripts\python.exe -m smart_cs.foundation validate-data
```

校验检查文件哈希、ID 唯一、组不跨集合、精确文本不跨集合；不能代替人工标注质检。完整向量 RAG、登录认证、审批与恢复、写操作幂等、会话数据库和图持久化在后续步骤继续完成。当前 pgvector 扩展可用，但没有把随机向量当作训练好的 Embedding 存入数据库。

技术依据：[SQLAlchemy asyncio](https://docs.sqlalchemy.org/en/20/orm/extensions/asyncio.html)、[Alembic](https://alembic.sqlalchemy.org/en/latest/tutorial.html)、[pgvector](https://github.com/pgvector/pgvector)、[scikit-learn LogisticRegression](https://scikit-learn.org/stable/modules/generated/sklearn.linear_model.LogisticRegression.html)。


## 首次分类基线结果及限制

固定训练 350、验证 50、测试 100 条；字符 TF-IDF + 逻辑回归的首次测试 accuracy=0.28，macro-F1≈0.2388。
该低基线说明跨场景表达的泛化不足，也反映当前合成材料的局限；它不会替换在线路由模型。
保留冻结测试与失败预测，不反复用测试集选参数。后续用开发/验证集分析标注一致性、歧义和同义覆盖，建立独立人工评测后再报告业务质量。
完整参数选择、逐类指标与预测位于 `.local/training/`，不把这一分数包装为真实用户或四 Agent 系统成绩。


## 本轮验收记录（2026-11-13）

- 41 项离线后端检查通过；测试使用临时 SQLite，不访问运行数据库。
- 8 项 Edge 浏览器检查通过；覆盖聊天、协作、重试、历史和多屏宽。
- 真实 PostgreSQL 隔离 Schema 验证通过：迁移、重复种子、状态事件、跨连接持久化和工作区过滤；验证 Schema 已清理。
- Alembic ORM/迁移一致性检查通过，未发现待生成差异。
- 真实模型通过意图→分派→工单→合规→汇总创建验收工单，API 可读取数据库记录；报告位于 `.local/foundation-runtime-verification.json`。
- 词项检索在 24 条合成 RAG 测试题上的 Recall@5=1.0、MRR@5≈0.9444。这只是 12 文档的小型封闭合成集合，不代表真实语义检索或回答准确率。

可复查报告：`.local/foundation-setup.json`、`.local/database-foundation-verification.json`、`.local/training/intent-baseline-report.json`、`.local/evaluation/retrieval-baseline.json`。
新增验证命令：`python scripts/verify_database_foundation.py`、`python scripts/evaluate_retrieval.py`、`python scripts/verify_foundation_runtime.py`。最后一个会调用真实模型并写入一张新的本地验收工单。
