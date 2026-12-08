"""Current docs and vector diagram. Exact graph edges come from the live API snapshot."""
import json
from html import escape
from smart_cs.settings import PROJECT_ROOT
from build_portfolio_docs import emit


def main():
    root=PROJECT_ROOT/'docs/portfolio';snapshot=json.loads((root/'workflow-snapshot.json').read_text(encoding='utf-8'))
    assert len(snapshot['nodes'])==15 and len(snapshot['edges'])==22
    graph=['flowchart TD']
    for node in snapshot['nodes']:graph.append('    '+node['id']+'["'+node['label'].replace('"','')+'<br/>'+node['id']+'"]')
    for edge in snapshot['edges']:graph.append('    '+edge['source']+(' -.-> ' if edge['conditional'] else ' --> ')+edge['target'])
    graph+=['    classDef intent fill:#e9f3ff,stroke:#4276a9','    classDef knowledge fill:#e9f7f2,stroke:#176f5b',
        '    classDef ticket fill:#fff5e5,stroke:#b17825','    classDef compliance fill:#f6ecf7,stroke:#98659f',
        '    class intent_router intent','    class knowledge_rag knowledge','    class ticket_handler ticket',
        '    class action_review,compliance_check,execution_review compliance']
    mermaid='\n'.join(graph)+'\n';(root/'orchestration.mmd').write_text(mermaid,encoding='utf-8')
    emit('docs/agent-orchestration.md','''
# 当前四Agent编排

本图从独立运行环境的`GET /api/workflow`导出，包含15个执行节点和22条内部边，快照见[workflow-snapshot.json](portfolio/workflow-snapshot.json)，可编辑源见[orchestration.mmd](portfolio/orchestration.mmd)。虚线为实际条件边，实线为固定边；省略框架start/end。

```mermaid
'''+mermaid+'''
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
''')
    emit('docs/architecture.md','''
# 当前工程架构

![工程结构](portfolio/architecture.svg)

这是本地演示原型，基于上游四Agent思路扩展。业务规则、资料许可与质量门槛见[数据卡](portfolio/data-card.md)和[证据表](portfolio/evidence.md)。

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

多Agent不是每轮四个模型全部调用，也不是任意自主并行。模型使用网关别名，未独立核验供应商内部权重。没有模型训练、真实支付、线上业务流量或生产准确率认证。

完整控制流见[四Agent编排](agent-orchestration.md)，权限/恢复实现及实际验证见第7–27步记录。旧的“尚未认证/审批”“模型直接写工单”“历史只在浏览器”描述不再适用。
''')
    # Small source-controlled SVG for an offline architecture overview.
    shapes=[]
    def box(x,y,w,h,title,lines=(),fill='#ffffff'):
        shapes.append(f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="12" fill="{fill}" stroke="#c4d7d0"/>')
        shapes.append(f'<text x="{x+18}" y="{y+30}" font-size="20" font-weight="600">{escape(title)}</text>')
        for i,line in enumerate(lines):shapes.append(f'<text x="{x+18}" y="{y+58+i*23}" font-size="15" fill="#52685f">{escape(line)}</text>')
    def arrow(x,y,a,b):shapes.append(f'<path d="M{x},{y} L{a},{b}" fill="none" stroke="#607e70" stroke-width="2" marker-end="url(#arrow)"/>')
    box(40,80,1160,86,'React / TypeScript 工作台',['会话 · 进度 · 引文 · 用户确认 · 客服审批 · 知识管理'], '#f0f7f3')
    box(40,210,1160,86,'FastAPI / 身份与持久化运行',['认证主体 · 请求幂等ID · RunService · SSE事件续读与显式恢复'])
    box(40,340,1160,160,'LangGraph：四Agent职责，确定性Supervisor与有限调度',['意图路由 → 按需知识 / 工单 → 合规；复合任务串行依赖，缺槽与失败可停止'], '#f0f7f3')
    for x,t,s in [(60,'意图 Agent','分类 / 实体'),(350,'知识 Agent','BGE / 引用支持'),(640,'工单 Agent','结构化计划'),(930,'合规 Agent','动作 / 正文 / 回执')]:
        shapes.append(f'<rect x="{x}" y="425" width="250" height="52" rx="8" fill="#ffffff" stroke="#c4d7d0"/>')
        shapes.append(f'<text x="{x+12}" y="446" font-size="16" font-weight="600">{t}</text><text x="{x+12}" y="466" font-size="13" fill="#52685f">{s}</text>')
    box(40,548,1160,86,'服务端授权与事务边界',['校验 → 审查 → 用户确认 / 必要独立审批 → 事实复核 → 工单 + 事件 + 幂等回执'])
    box(40,690,365,120,'PostgreSQL / pgvector',['业务事实、会话、审批、向量','官方检查点、事件与执行锁'])
    box(438,690,365,120,'本地模型 / 文件',['BGE-M3 1024维 + Reranker','PDF / HTML原件与版本哈希'])
    box(836,690,365,120,'Redis / Linux Worker',['签名证据缓存、独立任务队列','Celery；SQL为任务权威状态'])
    for args in [(620,166,620,210),(620,296,620,340),(620,500,620,548),(620,634,222,690),(620,634,620,690),(620,634,1018,690)]:arrow(*args)
    svg='<svg xmlns="http://www.w3.org/2000/svg" width="1240" height="890" viewBox="0 0 1240 890"><defs><marker id="arrow" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto"><path d="M0 0L10 5L0 10Z" fill="#607e70"/></marker></defs><rect width="1240" height="890" fill="#fbfdfb"/><g font-family="Microsoft YaHei,Segoe UI,sans-serif" fill="#173c2e"><text x="40" y="43" font-size="26" font-weight="700">智能客服多Agent系统 · 当前工程结构</text>'+''.join(shapes)+'<text x="40" y="856" font-size="15" fill="#52685f">本地演示 / 合成业务；工程能力已验证，生产业务质量及人工金标门槛仍未通过。</text></g></svg>'
    (root/'architecture.svg').write_text(svg,encoding='utf-8')
    print({'current_graph_nodes':15,'edges':22,'architecture_svg_created':True})


if __name__=='__main__':main()
