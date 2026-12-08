# 当前四Agent编排

本图从独立运行环境的`GET /api/workflow`导出，包含15个执行节点和22条内部边，快照见[workflow-snapshot.json](portfolio/workflow-snapshot.json)，可编辑源见[orchestration.mmd](portfolio/orchestration.mmd)。虚线为实际条件边，实线为固定边；省略框架start/end。

```mermaid
flowchart TD
    task_initialize["Supervisor 任务计划<br/>task_initialize"]
    task_dispatch["Supervisor 调度<br/>task_dispatch"]
    task_collect["Supervisor 收集结果<br/>task_collect"]
    task_after_review["任务审查结果<br/>task_after_review"]
    intent_router["意图路由 Agent<br/>intent_router"]
    supervisor_route["Supervisor 分派<br/>supervisor_route"]
    knowledge_rag["知识检索 Agent<br/>knowledge_rag"]
    ticket_handler["工单处理 Agent<br/>ticket_handler"]
    action_review["合规 Agent · 动作审查<br/>action_review"]
    compliance_check["合规审查 Agent<br/>compliance_check"]
    synthesize["Supervisor 汇总<br/>synthesize"]
    approval_gate["确认与人工审批<br/>approval_gate"]
    execute_action["事务执行<br/>execute_action"]
    execution_review["合规 Agent · 结果审查<br/>execution_review"]
    execution_synthesize["办理结果汇总<br/>execution_synthesize"]
    action_review --> compliance_check
    approval_gate --> execute_action
    compliance_check --> task_after_review
    execute_action --> execution_review
    execution_review --> execution_synthesize
    intent_router --> supervisor_route
    knowledge_rag -.-> compliance_check
    knowledge_rag -.-> task_collect
    supervisor_route -.-> compliance_check
    supervisor_route -.-> knowledge_rag
    supervisor_route -.-> task_initialize
    supervisor_route -.-> ticket_handler
    synthesize --> approval_gate
    task_after_review --> synthesize
    task_collect -.-> action_review
    task_collect -.-> task_dispatch
    task_dispatch -.-> action_review
    task_dispatch -.-> knowledge_rag
    task_dispatch -.-> ticket_handler
    task_initialize --> task_dispatch
    ticket_handler -.-> action_review
    ticket_handler -.-> task_collect
    classDef intent fill:#e9f3ff,stroke:#4276a9
    classDef knowledge fill:#e9f7f2,stroke:#176f5b
    classDef ticket fill:#fff5e5,stroke:#b17825
    classDef compliance fill:#f6ecf7,stroke:#98659f
    class intent_router intent
    class knowledge_rag knowledge
    class ticket_handler ticket
    class action_review,compliance_check,execution_review compliance

```

## 为什么15节点仍是4个Agent？

模型职责只有intent_router、knowledge_rag、ticket_handler、compliance_checker。合规角色在action_review、compliance_check、execution_review复用；Supervisor、有限调度、审批和事务执行都是确定性服务，不是额外大模型。

意图节点是每轮入口。简单请求按需走知识、工单或合规；未知/低置信度先澄清。复合请求将模型建议编译为有限依赖计划，按前置任务串行调度知识和工单节点，缺槽再询问，前置证据失败停止后续写入；不是每个请求都同时调用四个模型。

## 人工中断和真实写入

工单Agent只提出类型化计划，服务端检查身份、资源、额度、版本及缺槽，动作/出站审查后才发布草稿。approval_gate保存待确认申请并中断；用户确认及必要的独立客服审批通过后，用服务端恢复命令进入execute_action，事务内重新校验并提交一次，随后审查回执。

只读请求也可能经过后部空操作节点：没有写计划时不创建审批、不提交业务。箭头表示可达控制流，不代表无条件执行写操作。审批拒绝、过期、事实变化、服务失败和证据不足都可能停止办理；不能用“图运行结束”代替“业务完成”。

## 持久化与界面

运行、事件、消息和审批在PostgreSQL；官方PostgreSQL Checkpointer与会话执行锁结合。React按持久化事件ID读取SSE，展示实际节点、模型别名、任务依赖、引用及确认卡；只读重播不执行模型。进度流不是逐Token输出，不发送内部提示、模型推理或未审查草稿。

核心代码：[supervisor.py](../src/smart_cs/agents/supervisor.py)、[tasks.py](../src/smart_cs/services/tasks.py)、[approvals.py](../src/smart_cs/services/approvals.py)、[execution.py](../src/smart_cs/services/execution.py)、[durable](../src/smart_cs/durable)。

当前模型别名见[角色配置](agent-models.md)，实测失败见[证据表](portfolio/evidence.md)，真实录制与自动模拟确认说明见[演示脚本](portfolio/demo-runbook.md)。
