"""Final project entry points, generated only from retained demo/evaluation evidence."""
import json
from smart_cs.settings import PROJECT_ROOT
from build_portfolio_docs import emit


def main():
    root=PROJECT_ROOT/'.local/portfolio';r=json.loads((root/'recording.json').read_text(encoding='utf-8'))
    assert any(c.get('business_completed') for c in r['cases'])
    names={'01-checkpoint-recovery-and-confirmation':'恢复后证据不足，停止写入','02-manual-ticket-resolved-and-closed':'人工示例：处理中→解决→关闭',
        '03-foreign-order-refusal':'跨用户订单拒绝','04-agent-registration-and-consent':'Agent登记、明确确认、回执与幂等','05-rag-and-original-citation':'真实RAG及引用正文'}
    qa=json.loads((root/'video-qa.json').read_text(encoding='utf-8'))
    lengths={c['file']:c['duration_seconds'] for c in qa['clips']};assert qa['passed']
    rows='\n'.join(f"| {names[c['id']]} | {lengths[c['file']]:.1f}秒 | [视频](../../.local/portfolio/{c['file']}) / [字幕](../../.local/portfolio/{c['captions']}) |" for c in r['clips'])
    emit('docs/portfolio/demo-runbook.md','''
# 真实演示与复现

独立交付数据库与18000端口，新建合成账号；原8000服务和原业务记录保留。视频为1440×900 WebM，原速、无剪切，同名VTT为字幕。账号在创建页面前经API登录，密码不进入画面；没有请求Mock、伪造消息或预填成功回执。

| 内容 | 时长 | 本机文件 |
| --- | ---: | --- |
'''+rows+'''

01不是成功闭环：初次本地向量加载失败，显式恢复同一会话后仍因证据不足停止写入，保留为异常案例。04是调用前另行声明的普通工单登记，不替换01或第26步评分。没有声称录到单轮知识加写入的完整成功。

02为独立人工登记夹具，从processing继续resolved和closed；created→processing发生在前一次录制，原始片段在attempts/raw中。它与04的Agent工单不同，不混作全自动链路。

03中B查询A的订单，直接API为404，聊天保守拒绝，没有泄露商品或创建工单。04中确认前按钮不可用、直接执行被阻止，脚本模拟明确用户确认后提交实际事务并复用幂等回执；模拟确认不是人工评测标签，也不是模型授权。05展示真实检索、生成、合规与原文切片；不把引文存在当成人工语义正确率。

## 面试演示顺序

1. 展示05，说明PDF/HTML→切片→BGE/pgvector→重排→引用→合规。
2. 展示04，在确认卡暂停，说明模型只有计划权、服务端掌握执行权。
3. 展示02，区分人工状态机与Agent保护链路。
4. 展示03和01，说明越权、前置依赖失败、恢复和仍未解决的质量问题。
5. 打开evidence.md，解释单/多Agent负向结果、冷暖条件、人工金标与未知费用。

原始结果、恢复关联、录制技术失败和字幕留在.local/portfolio/；录制不作为新评测集。prepare_portfolio.py负责独立环境与夹具，frontend/record-portfolio.mjs负责真实浏览器。已有started标记不会静默重发；需要新录制时先另存证据并明确声明新案例/恢复动作，不反复挑选成功。

本次曾遇到本地CUDA_Host分配失败、令牌刷新、控件定位和Docker依赖中断；保留日志与原始片段，只修复录制工具及依赖重启策略，没有调整Agent提示、角色模型、RAG阈值或候选标签迎合演示。
''')
    emit('README.md','''
# 智能客服多Agent系统

基于开源项目扩展的本地演示：Python/FastAPI后端、React/TypeScript工作台，可追溯RAG、受审批保护的工单、持久化运行和恢复。四个Agent为意图路由、知识检索、工单处理、合规审查；Supervisor负责确定性分派和汇总。

实现包含AI编程辅助，业务数据为合成示例，不对接真实支付，不宣称线上流量或生产准确率。源自[bcefghj/smart-cs-multi-agent](https://github.com/bcefghj/smart-cs-multi-agent)，保留[MIT LICENSE](LICENSE)，来源与扩展见[贡献说明](docs/portfolio/contributions.md)。

## 项目展示

- [简历条目](docs/portfolio/resume.md)：大模型应用/Agent开发方向，移除未核验成绩。
- [工程架构](docs/architecture.md) · [当前编排](docs/agent-orchestration.md) · [实际图快照](docs/portfolio/workflow-snapshot.json)。
- [数据卡](docs/portfolio/data-card.md) · [实测证据与失败](docs/portfolio/evidence.md) · [真实视频和演示](docs/portfolio/demo-runbook.md)。
- [文档导航](docs/README.md) · [数据目录导航](data/README.md) · [数据审查与初始化](docs/data-audit-and-setup.md)。
- [新环境及恢复](docs/implementation-history/27-deployment-and-restore.md) · [实施顺序](docs/implementation-roadmap.md)。
- [面试核对](docs/interview/project-qa.md) · [STAR叙述](docs/interview/star-method.md)。

![当前工程架构](docs/portfolio/architecture.svg)

## 已实现

| 能力 | 实际实现 |
| --- | --- |
| 四Agent | LangGraph共享状态、条件分派、有限依赖与缺槽继续；最多6任务/1写动作/8步 |
| 文件RAG | 原始PDF/HTML、本地1024维BGE-M3、pgvector精确余弦、专用重排、权限及有效版本过滤 |
| 引用与拒答 | 结构化陈述、逐字引文、单独支持审查、发送前重鉴权，不足时澄清 |
| 业务保护 | 7个类型化工具、服务端校验、审查、用户确认、必要独立审批、事务复核和幂等回执 |
| 持久化 | 三角色认证、PG会话与官方检查点、持久化运行/事件、SSE重读及显式恢复 |
| 工程交付 | Linux Celery Worker、签名缓存与预算、逐次usage、Trace关联、非root镜像、迁移和恢复 |

## 实测范围

冻结候选2100条，未训练或微调，独立人工金标准仍为0。第26步399项组件中可回答RAG发布23/32，无答案干净拒答16/16；12个合成工作流中单控制器10/12、统一模型多Agent5/12、当前角色多Agent6/12，没有证明多Agent完成率优势。

第27步422项后端检查中359通过、63跳过，另有5项新增交付检查、290项真实PostgreSQL专项、32项受控API浏览器回归及三角色真实API验证；33表27,697行、110文件恢复一致。CI已配置，本次未在远端执行。分母、错误和源文件哈希见[证据表](docs/portfolio/evidence.md)。

暖缓存检索收益不是最终答复整体加速；引文存在不等于语义正确；程序契约、录制成功和模拟审批不能替代生产业务正确率。

## 已配置电脑启动

双击根目录“启动智能客服.cmd”，或在项目根目录执行：

```powershell
.\\.venv\\Scripts\\python.exe start.py --open-browser
```

聊天页：http://127.0.0.1:8000/；接口文档：http://127.0.0.1:8000/docs。根.env和.venv保持原位，密钥只留本机，不进入前端、镜像或展示包。[角色模型配置](docs/agent-models.md)。新电脑按[交付说明](docs/implementation-history/27-deployment-and-restore.md)重建环境，不搬运.venv。独立演练使用18000/65432；空库需导入资料并建立兼容索引，或恢复完整备份后启用RAG。

## 代码定位

```text
src/smart_cs/
  api/              FastAPI、认证与管理
  agents/           四模型职责与图
  services/         任务、订单、工单、合规、审批和执行
  ingestion/        解析、原件快照与分块
  retrieval/        过滤、召回、重排与引用
  persistence/      会话与官方PG检查点
  durable/          运行、事件、取消和恢复
  background/       Linux Worker与任务交付
  evaluation/       冻结候选、指标与消融
  performance/      按需改写、签名缓存与预算
frontend/src/       React聊天及业务工作台
data/               来源清单、合成业务、评测候选
migrations/         增量迁移
deploy/             隔离交付Compose
docs/portfolio/     简历、来源、数据卡、证据
```

公开前核对附件来源和许可、扫描实际密钥，只选择已核验的合成演示。当前没有替用户创建或推送个人远端仓库。
''')
    models={n['role']:n['model'] for n in json.loads((PROJECT_ROOT/'docs/portfolio/workflow-snapshot.json').read_text(encoding='utf-8'))['nodes'] if n.get('role')}
    rows='\n'.join(f'| {role} | {model} |' for role,model in models.items())
    emit('docs/agent-models.md','''
# 当前角色模型配置

本次GET /api/workflow返回的网关请求别名如下；不代表独立核验的供应商权重、官方版本或能力排名。

| 角色 | 请求模型别名 |
| --- | --- |
'''+rows+'''

Supervisor、任务调度、审批和事务执行不另设大模型。合规角色在动作、出站、回执多个节点复用；向量与重排是本地BGE-M3 GGUF和bge-reranker-v2-m3，聊天生成走兼容网关。

MODEL_NAME是公共默认；INTENT_MODEL_NAME、KNOWLEDGE_MODEL_NAME、TICKET_MODEL_NAME、COMPLIANCE_MODEL_NAME可覆盖。角色支持同前缀OPENAI_BASE_URL/API_KEY及TEMPERATURE/TIMEOUT；跨服务必须显式提供该角色密钥。只在根.env配置，修改后重启，不发送到聊天或前端。

第25步52条角色小样本不足自动更换模型，保留原配置。第26步单/多Agent对照未证明多Agent完成率更高，不把早期18次样例、单次耗时或未核验官方页面作为通用能力/成本结论。[实测证据](portfolio/evidence.md)。

实现：[models.py](../src/smart_cs/models.py)。每轮agent_models、agent_steps及model_call_records反映实际角色与尝试；usage缺失保持unknown，网关计价未提供，美元费用为空。
''')
    bag=PROJECT_ROOT/'docs/interview/baguwen.md';text=bag.read_text(encoding='utf-8')
    notice='> 通用学习笔记，不是本项目实现或业绩清单。实际能力与数字以[证据表](../portfolio/evidence.md)和[简历条目](../portfolio/resume.md)为准；Milvus、MCP、微调、并行等讨论不能当作已完成工作。\n\n'
    if notice not in text:emit('docs/interview/baguwen.md',notice+text)
    print({'overview_updated':True,'demo_clips':len(r['clips']),'model_roles':len(models)})


if __name__=='__main__':main()
