# 当前工程架构

![工程结构](portfolio/architecture.svg)

这是面向电商售后场景的多智能体客服系统：四类 Agent 负责意图路由、知识检索、工单处理与合规审查，确定性 Supervisor 负责调度，服务端掌握确认、审批与执行权。业务规则、资料许可与质量门槛见[数据卡](portfolio/data-card.md)和[证据表](portfolio/evidence.md)。

## 从请求到业务结果

1. React通过FastAPI登录，主体由服务端会话确定；前端提交消息和幂等请求ID，不能指定可生效的用户身份或审批状态。
2. RunService将运行命令落到PostgreSQL；后台执行器与订阅分离，SSE读取持久化事件。取消和恢复是明确命令，读取历史不是恢复动作。
3. LangGraph意图入口根据上下文分派。Supervisor和有限调度器编译任务依赖，最多6任务、1个写动作、8步；需要信息时保存状态等待补槽。
4. 知识Agent调用真实本地BGE/pgvector与专用Reranker，结构化回答绑定引文并单独检查支持性；工单Agent提出Pydantic计划，访问同一套授权业务服务。
5. 合规角色分别审查动作、出站正文和已提交回执。模型允许不授予执行权；用户确认、必要的独立客服审批和执行时事实复核均由服务端实施。
6. 执行事务同时提交工单、事件、额度占用及动作回执。动作ID幂等，提交后的回复失败保留实际结果；恢复或重复请求读取已有回执。

## 模块与存储

| 模块 | 实际职责 |
| --- | --- |
| api、schemas | FastAPI契约、认证、精确Origin、管理员接口及安全错误码 |
| agents、services/tasks.py | 四模型职责、确定性Supervisor、有限依赖和缺槽继续 |
| ingestion、retrieval | PDF/HTML等解析、原件哈希、版本化分块、真实向量、BM25/RRF及重排实验 |
| services/access.py、retrieval/dense.py | 在SQL排序之前过滤权限、发布状态和有效版本；引用发送前重鉴权 |
| services/actions.py、compliance.py、approvals.py、execution.py | 7个类型化业务工具、双阶段审查、审批快照、事务执行及幂等 |
| db、repositories、migrations | PostgreSQL业务、知识、数据集和15阶段增量迁移；金额与归属约束 |
| persistence、durable | 官方PG检查点、同连接执行锁、过期执行令牌、运行事件、SSE续读和显式恢复 |
| background | Linux Celery Worker、独立Redis传输、PostgreSQL任务权威状态和受限数据库账号 |
| performance、observability、tracing | 按需改写、签名证据缓存、预算/重试/并发、逐次usage、运行与Trace关联 |
| frontend/src/product | 用户工单、客服分派/审批、知识入库与索引管理、运行观测 |
| delivery.py、deploy、scripts | 非root容器、空库初始化、备份/恢复、独立环境和回归验收 |

PostgreSQL保存业务事实、知识原文/切片、pgvector、会话、审批、回执及持久化运行；图检查点在专用schema。Redis缓存不是审批或业务事实来源，任务Redis是交付传输。原始文件在data及任务附件目录，备份必须连同数据库和哈希清单。

在线默认是pgvector精确余弦召回，不是ANN/HNSW或Milvus；BM25/RRF为显式可选实验，未因“接入”就设默认。FAISS随机向量、内存存储和旧MCPToolServer保留为离线演示/测试兼容，不作为在线真实检索、业务数据库或外部MCP标准服务的证据。

## 约束

多 Agent 按需调用：Supervisor 根据意图选择知识检索或工单分支，合规审查与汇总按流程执行。模型通过统一网关别名调用，评测口径、冻结数据与指标证据见[评测报告](portfolio/agent-benchmark.md)与[证据表](portfolio/evidence.md)。

完整控制流见[四Agent编排](agent-orchestration.md)，权限/恢复实现及实际验证见第7–27步记录。旧的“尚未认证/审批”“模型直接写工单”“历史只在浏览器”描述不再适用。
