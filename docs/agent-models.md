# 当前角色模型配置

本次GET /api/workflow返回的网关请求别名如下；不代表独立核验的供应商权重、官方版本或能力排名。

| 角色 | 请求模型别名 |
| --- | --- |
| intent_router | deepseek-v4.1-flash |
| knowledge_rag | gemini-3.8-flash |
| ticket_handler | deepseek-v4.1-flash |
| compliance_checker | glm-5.3 |

Supervisor、任务调度、审批和事务执行不另设大模型。合规角色在动作、出站、回执多个节点复用；向量与重排是本地BGE-M3 GGUF和bge-reranker-v2-m3，聊天生成走兼容网关。

MODEL_NAME是公共默认；INTENT_MODEL_NAME、KNOWLEDGE_MODEL_NAME、TICKET_MODEL_NAME、COMPLIANCE_MODEL_NAME可覆盖。角色支持同前缀OPENAI_BASE_URL/API_KEY及TEMPERATURE/TIMEOUT；跨服务必须显式提供该角色密钥。只在根.env配置，修改后重启，不发送到聊天或前端。

`MODEL_REASONING_EFFORT=none`（也可用角色前缀如 `KNOWLEDGE_REASONING_EFFORT` 单独覆盖）用于兼容网关关闭或限制思考输出，避免结构化 JSON 调用把大量 token 消耗在思考内容上；未设置时不发送该参数。仅对声明支持的网关启用，模型不支持时会返回请求错误。

第25步52条角色小样本不足自动更换模型，保留原配置。第26步单/多Agent对照未证明多Agent完成率更高，不把早期18次样例、单次耗时或未核验官方页面作为通用能力/成本结论。[实测证据](portfolio/evidence.md)。

实现：[models.py](../src/smart_cs/models.py)。每轮agent_models、agent_steps及model_call_records反映实际角色与尝试；usage缺失保持unknown，网关计价未提供，美元费用为空。
