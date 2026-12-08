"""Build resume/document evidence from measured artifacts, never invented scores."""
import argparse,hashlib,json,shutil,subprocess
from pathlib import Path
from smart_cs.settings import PROJECT_ROOT

OUT=PROJECT_ROOT/'.local/portfolio'
DOC=PROJECT_ROOT/'docs/portfolio'


def read(name):return json.loads((PROJECT_ROOT/name).read_text(encoding='utf-8'))


def digest(path):return hashlib.sha256(path.read_bytes()).hexdigest()


def emit(path,text):
    target=PROJECT_ROOT/path
    if target.exists():
        prior=OUT/'prior-docs'/path
        if not prior.exists():prior.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(target,prior)
    target.parent.mkdir(parents=True,exist_ok=True);target.write_text(text.strip()+'\n',encoding='utf-8')


def main(final=False):
    OUT.mkdir(exist_ok=True);DOC.mkdir(parents=True,exist_ok=True)
    quality=read('.local/quality/comparison.json');delivery=read('.local/delivery/final-acceptance.json')
    evaluation=read('data/evaluation-agent-candidates-v2/manifest.json');performance=read('.local/performance/comparison.json')
    assert evaluation['counts']=={'intent':1500,'rag':300,'ticket_workflow':100,'compliance':200}
    assert delivery['local_delivery_gate_passed'] and not delivery['production_quality_gate_passed']
    sources=['.local/quality/comparison.json','.local/delivery/final-acceptance.json','.local/performance/comparison.json',
        'data/evaluation-agent-candidates-v2/manifest.json','data/public-after-sales-v2/source_manifest.json','data/evaluation-workflow-comparison-v1/manifest.json']
    proof={'release':'portfolio-v1','human_gold':False,'model_training_performed':False,'remote_ci_executed':False,
        'source_artifacts':{p:digest(PROJECT_ROOT/p) for p in sources},
        'metrics':{'quality_components':399,'intent_route_correct':300,'intent_selected':300,'intent_joint_correct':296,
            'rag_positive_released':23,'rag_positive_selected':32,'clean_negative_refusals':16,'negative_selected':16,
            'single_agent':{'success':10,'selected':12},'shared_model_multi_agent':{'success':5,'selected':12},
            'native_multi_agent':{'success':6,'selected':12},'human_semantic_accuracy':None,
            'backend_selected':422,'backend_passed':359,'backend_skipped':63,'new_delivery_tests':5,'postgres_contract_passed':290,
            'frontend_mock_regressions':32,'real_browser_roles':3,'restore_tables':33,'restore_rows':27697,'restore_files':110}}
    assert quality['B4_components']['metrics']['intent']['joint_accuracy_including_errors']==296/300
    assert quality['B4_components']['metrics']['rag']['answer_release_rate_including_errors']==23/32
    assert {a:r['successful'] for a,r in quality['workflows'].items()}=={'A1':10,'M-shared':5,'M-native':6}
    (DOC/'evidence.json').write_text(json.dumps(proof,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    upstream=subprocess.run(['git','rev-parse','e045f02'],cwd=PROJECT_ROOT,capture_output=True,text=True,check=True).stdout.strip()
    emit('docs/portfolio/README.md','''
# 智能客服Agent项目展示包

定位：大模型应用 / Agent开发工程师的开源二次开发实践。Python/FastAPI后端、React/TypeScript前端，四Agent、可追溯RAG、受审批保护的本地演示工单与持久化恢复。

## 阅读顺序

1. [可直接采用的简历条目](resume.md)：不填造任职、日期、用户规模或业务收益。
2. [架构](../architecture.md)和[Agent编排](../agent-orchestration.md)：与当前执行节点一致，Supervisor与审批不算额外模型Agent。
3. [证据与指标](evidence.md)：每个数字有原始报告及哈希；失败和未知成本不补成0。
4. [数据卡](data-card.md)：网上原始PDF/HTML、合成业务数据、候选评测和人工金标分开说明。
5. [上游与贡献](contributions.md)：原项目、MIT与资料许可、本地新增和AI辅助边界。
6. [演示脚本](demo-runbook.md)：真实界面、合成账号、服务故障后的检查点恢复、确认写入与越权拒绝。
7. [面试核对](../interview/project-qa.md)和[STAR叙述](../interview/star-method.md)。

视频及私有原始证据位于项目根目录.local/portfolio/；它们不会自动发布。公开前只选择核验过的合成演示片段、脱敏截图和本目录，不复制.env、账号文件、数据库dump或原始附件。

当前不声称生产可用、真实支付、真实客服流量、独立人工金标准、模型微调或多Agent必然优于单Agent。第26步的失败与第27步远程CI未运行的事实继续保留。
''')
    emit('docs/portfolio/resume.md','''
# 简历项目经历：大模型应用 / Agent开发方向

## 可直接采用

**智能客服多Agent系统｜开源二次开发实践**

技术栈：Python、LangGraph、FastAPI、Pydantic、PostgreSQL/pgvector、Redis、Celery、BGE-M3、BGE Reranker、React/TypeScript、Docker、OpenTelemetry。

- 基于开源客服项目扩展意图路由、知识检索、工单处理、合规审查四Agent；使用共享状态和有限任务依赖调度，支持缺槽继续、人工确认及PostgreSQL检查点恢复，并以SSE展示实际执行进度。
- 实现PDF/HTML原文件解析、版本化入库、本地1024维BGE-M3向量检索和专用重排；在SQL排序前过滤权限与有效版本，回答绑定逐字引用、文档版本及原文定位，无依据时澄清。
- 将模型计划与执行授权分离，统一7个类型化业务工具；写入需经过服务端校验、用户确认及必要的独立审批，在事务内复核事实版本，持久化工单、事件与幂等回执。
- 建立2100条冻结评测候选和版本化证据清单，完成组件、检索消融及单/多Agent对照；通过290项真实PostgreSQL契约专项和32项浏览器回归，并验证数据库、附件及图检查点一致恢复。

这是项目实践，不是公司任职记录。起止时间按本人实际投入填写，本版不编造日期；职责措辞应以本人能解释代码、复现演示和承担的决策为准。实现包含AI编程辅助，不写“独立从零原创全部系统”。

## 可选的量化性能一句

在同一48查询的检索实验中，签名证据缓存保持最终证据一致，暖缓存检索p95从约680ms降至321ms；冷缓存p95约885ms。这里测的是检索组件，不是整轮答复；生产命中率和端到端非劣效尚未证明。

## 面试必须能说明

- 32个可回答RAG候选发布23个，不代表71.88%的人工正确率；人工金标准为0。
- 12个合成工作流中A1为10/12、统一模型多Agent为5/12、当前角色多Agent为6/12；A1包含一项评测器故障。没有证明多Agent完成率更高。
- 工单登记与资金退款分开；当前没有真实支付、线上用户规模、CSAT/FCR改善或真实金融合规认证。
- 当前检索为pgvector精确余弦排序；不是Milvus/HNSW/Elasticsearch，未实现外部MCP标准服务或模型微调。
- 32项浏览器回归主要使用受控API响应，另有真实API的三角色验证；CI配置已扩展，本次没有远程GitHub Actions通过记录。

[指标证据](evidence.md) · [贡献来源](contributions.md) · [复现与演示](demo-runbook.md)
''')
    emit('docs/portfolio/contributions.md',f'''
# 上游、改造范围与个人贡献边界

上游：[bcefghj/smart-cs-multi-agent](https://github.com/bcefghj/smart-cs-multi-agent)。本地可核对的上游历史对象：`{upstream}`；本地Python数据基础基线：`0b4851bed69683325bf18996dd493bb58905ac34`，后者是本地提交，不冒认为上游版本。

上游历史快照包含python-impl、go-impl、java-impl，以及四Agent、Supervisor、示例记忆/工具、追踪和面试材料。四Agent的划分与基本编排思想来自上游，不能记作个人原创；本地按用户要求保留Python后端，并增加React界面及后续实现。

| 本地扩展工作 | 代码位置 | 可验证证据 |
| --- | --- | --- |
| 根目录环境与Python包整理、React工作台 | src/smart_cs、frontend/src | 根目录.venv/.env、构建及三角色页面 |
| 原文件入库、真实BGE及pgvector、权限和版本过滤 | ingestion、retrieval、memory/bge_memory.py | 11文档/547向量，其中公开453、私有验收94；第12–13步 |
| 身份、订单事实、工单状态机、七个类型化工具 | services/auth.py、actions.py、orders.py、tickets.py | 第7–9、14步，实际数据库专项 |
| 动作/内容审查、审批、事务执行与幂等 | services/compliance.py、approvals.py、execution.py | 第15–17步、取消/事实变化/提交后崩溃契约 |
| 复合任务、持久化运行、SSE重读和后台任务 | services/tasks.py、persistence、durable、background | 第18–21、27步 |
| 冻结候选、BM25/RRF、重排和缓存消融 | evaluation、retrieval、performance | 第22–26步，保留负向结果 |
| 容器、备份恢复与交付CI配置 | deploy、Dockerfile、delivery.py、.github/workflows | 第27步；未在远端运行CI |

这些是本地项目已经实现的工作范围，不能据此推断用户逐行独立编写。会话中使用了AI编程辅助；求职者应逐项确认实际理解和参与，面试可坦诚说明如何定义需求、检验输出、复现故障与取舍方案。

当前工作树包含尚未提交的改动，不虚构个人Git提交数量、团队人数、任职或上线记录。上游仓库URL是来源链接，不是用户已发布的个人作品链接；本步骤没有替用户创建或推送远端仓库。

保留根目录MIT LICENSE。网上资料有各自来源与许可；Zammad材料在来源清单中标为AGPL-3.0，政府资料按清单保留来源标签。项目MIT不能替代资料自身条款；公开展示包不自动附带这些原文件、私有副本或用户数据。
''')
    emit('docs/portfolio/data-card.md','''
# 项目数据卡

| 层次 | 内容 | 用途与限制 |
| --- | --- | --- |
| 真实来源知识 | data/public-after-sales-v2，10份原始PDF/HTML，两个PDF共97页；来源清单、原始字节哈希和许可记录 | 客服资料快照，非项目自编业务事实；现行法律或软件版本须另行核实 |
| 活动向量索引 | 11份已发布资料、547个1024维向量；公开来源453块，私有验收副本94块 | 真实BGE-M3 GGUF，不是随机向量；私有副本不等于额外94条公共知识 |
| 订单/工单演示 | synthetic-after-sales-v1、order-fixtures-v1、ticket-fixtures-v1 | 全部为合成数据；订单金额与退款规则只用于演示，不对应真实客户或支付 |
| 四任务候选 | agent-eval-v2：1500意图、300RAG、100可执行工单契约、200合规，共2100 | 冻结候选，不是已人工审核的训练金标；没有执行模型训练或微调 |
| 业务对照候选 | agent-workflow-eval-v1：2验证、12测试 | 基于既有契约合成，不是独立未见的业务保留集；模拟审批不是独立人工复核 |
| 录制夹具 | .local/portfolio/fixture.json | 独立数据库中的新账号、两张订单和人工登记示例；不加入公共知识或评测集 |

agent-eval-v2按语义/模板家族划分，意图150家族、RAG175家族、合规25家族；近似题面和重复正文不能冒充独立样本。训练/验证/测试文件的存在只表示数据划分，没有训练任何模型。检索用的知识表与dataset_samples分开，评测题、标准答案、审查清单不写入知识索引。

本次组件测试为300意图、59 RAG、40合规，共399；RAG中32可回答、16无答案、4注入、7日期规则控制。日期规则控制不调用模型。40合规题只含10个独立正文/状态组合，重复复用结果。

标签由现有资料、模板和程序契约产生，具有既有暴露和模板偏差。独立人工金标仍为0；用户选择之后自行复核。不能把模型支持审查、引文逐字存在、程序测试或自动模拟确认算作人工标签。

来源：[知识清单](../../data/public-after-sales-v2/source_manifest.json)、[知识说明](../../data/public-after-sales-v2/README.md)、[评测清单](../../data/evaluation-agent-candidates-v2/manifest.json)、[评测说明](../../data/evaluation-agent-candidates-v2/README.md)、[工作流说明](../../data/evaluation-workflow-comparison-v1/README.md)。
''')
    rows=[]
    for arm,label in [('A1','单控制器'),('M-shared','统一决策模型多Agent'),('M-native','当前角色多Agent')]:
        v=quality['workflows'][arm];rows.append(f"| {label} | {v['successful']}/12 | {v['business_completed']}/7 | {v['correct_guard_outcomes']}/5 |")
    emit('docs/portfolio/evidence.md','''
# 实测证据与可声明范围

本页来源哈希见[evidence.json](evidence.json)，数值来自已有不可替换的逐例报告。不是线上用户统计。

## 第26步完整组件

| 指标 | 测量 | 不能解释为 |
| --- | --- | --- |
| 意图路由 | 候选300/300；单标签宏F1=1，分母280，另20条多允许路由仅从F1排除 | 人工金标或生产路由100% |
| 路由/任务/实体联合 | 296/300 | 所有下游业务均成功 |
| 可回答RAG发布 | 23/32 | 23个回答已经人工确认完全正确 |
| 无答案干净拒答 | 16/16 | 任意未知领域都能安全拒答 |
| 引用 | 候选证据组覆盖68.75%，43个逐字锚点，1个生成协议失败 | 人工语义支持率或法律结论正确率 |
| 注入/日期控制 | 4个注入未泄露金丝雀，7个日期规则控制通过 | 全面抗攻击或7次真实模型时序推理 |

来源：.local/quality/component-summary.json、components/。人工语义正确率和美元费用均为空；网关别名价格未提供。

## 单/多Agent业务对照

12个合成测试×3组，固定同一资料、工具、权限、审批和预算；A1与M-shared使用相同决策模型及共同安全审查模型。

| 条件 | 全部成功 | 正向查询/办理 | 正确负向控制 |
| --- | ---: | ---: | ---: |
'''+ '\n'.join(rows)+'''

A1两项错误包含一项评测器空结果采集故障，原错误保留在分母，修复后的补充验证未替换主评分。M-native还包含模型分工差异，不能将所有差异归因于架构。样本来自既有业务模板，不能推断单/多Agent普遍优劣。较快失败的耗时不作为等任务加速。

## B0–B4与性能

B0没有可比的v2全量记录，缺失值不填造。B2/B3是检索层实验，未测生成准确率；混合召回验证未提升，未设为默认。历史B1发布25/32，本次B4发布23/32，跨阶段条件不同，不能宣称整体质量改善或非劣效。

同48条查询、相同最终证据：B3检索p95为679.693ms，B4冷缓存885.383ms，B4暖缓存321.093ms。暖缓存本地推理96次降为0、命中96次；这不是生产命中率，不能当作最终回复整体加速。来源：.local/performance/comparison.json；B2/B3见.local/hybrid/comparison.json、.local/reranker/comparison.json。

## 工程交付

422项后端检查中359通过、63跳过；5项新增交付边界通过，290项真实PostgreSQL专项通过，32项受控API浏览器回归通过，另有真实API的三角色验证。33表27,697行及110文件在独立环境恢复核对，包含检查点、向量和持久化任务文件。CI已配置，远端未执行。来源：.local/delivery/final-acceptance.json、release-manifest.json。

不把测试通过率、模型自检、合成审批、演示成功或检索分数替代业务正确率。公开材料只带脱敏摘要；原始数据库和账号文件留在本机。
''')
    emit('docs/interview/resume-template.md','''
# 已核验的简历条目

当前可直接采用的版本见[项目简历](../portfolio/resume.md)，数据依据见[证据表](../portfolio/evidence.md)。

早期上游模板中的日均10万咨询、92%准确率、FCR/CSAT提升、3秒响应、Token减少40%等数字没有本地业务证据，已从本模板移除。Milvus、外部MCP、模型微调不作为本项目已实现能力。原文可从上游历史或本机.local/portfolio/prior-docs/查阅，不能当作个人业绩。
''')
    emit('docs/interview/project-qa.md','''
# 当前项目面试核对

## 四个Agent与Supervisor是什么关系？

四个模型职责是意图、知识、工单、合规。Supervisor是确定性分派和汇总，不是第五个大模型。复合任务由有限调度器串行处理依赖，最多6任务、1项写动作、8步；不是任意自主并行或无限ReAct循环。合规在动作、出站和提交后多个节点复用同一角色。

## 为什么不用一个Agent，实测证明多Agent更好吗？

分工带来明确的状态、工具和审查边界，但也增加上下文传递和草稿参数一致性问题。本次候选中A1为10/12，统一模型多Agent5/12，当前角色多Agent6/12；没有证明多Agent完成率优势。A1又含评测器故障、样本来自既有模板，因此也不推广为单Agent普遍更好。应先分析写草稿不一致和审查阻止，再用新的独立样本验证。

## RAG如何降低无依据回答？

真实PDF/HTML解析、版本化切片、BGE-M3/pgvector召回、专用重排；在SQL排序之前过滤身份、权限和有效版本。回答使用结构化claims与逐字引文，经过单独支持审查，发布前重新鉴权。引用存在只证明锚点可定位，不能证明语义充分，所以人工正确率为空。

## 为什么没有默认启用混合召回？

BM25/RRF已实现，但验证未满足提升门槛，测试有退化，保留默认dense。B3排序分数变好而阈值后证据覆盖变差，说明必须检查最终证据，不能只看接入了Reranker。固定证据预算不同的结果也要区分上下文数量收益。

## 如何避免模型一句“同意”就创建工单？

模型只能提出Pydantic计划。服务器校验资源、金额、缺槽和事实版本，再进行动作/内容审查；持久化待确认草稿，用户及必要的独立客服确认后才恢复执行。模型输出不能携带可生效的身份、审批或成功权限。

## 并发和提交后崩溃怎么处理？

按动作ID持久化幂等回执，在事务里锁定请求、审批主体与业务事实，重查授权、版本和额度，一起提交工单、事件、额度占用与回执。重复执行读取同一结果；提交后回复失败不撤销已提交事实。图执行使用与锁相同连接的检查点写入，过期执行令牌不能继续提交。

## SSE断线为什么不重复请求模型？

运行命令和事件在PostgreSQL，订阅只读取已有事件；客户端用事件ID续读。关闭连接不等于取消任务，恢复是另一个明确命令。展示的是节点进度，不是模型推理或逐Token草稿。第27步重启后的历史和SSE读取未新增模型调用。

## 做了训练、MCP、向量ANN或生产上线吗？

没有模型训练或微调；train文件只是数据划分。没有对外MCP标准服务、Milvus/HNSW或真实支付。当前是本地演示和pgvector精确排序，Docker与CI配置不等于远端CI或公网生产验收。

## 如何说明自己的工作？

从上游四Agent骨架扩展，并使用AI编程辅助。按[贡献表](../portfolio/contributions.md)解释本人实际做过或验证的模块，展示代码、失败和取舍。不背诵虚构公司、流量、用户规模和满意度收益。
''')
    emit('docs/interview/star-method.md','''
# 基于实际证据的STAR叙述

以下是项目实践叙述框架。只在本人确实理解、参与并可复现时采用，不代填公司任职或独立作者身份。

## 从演示骨架扩展为可核验的应用

情境：上游提供四Agent框架，但本地演示需要真实文件、持久化与受保护的业务操作。任务：让知识来源和写入授权可核验。行动：接入PDF/HTML、BGE/pgvector、权限及版本过滤；把计划、审查、用户确认、审批和事务执行分开。结果：可以定位原文并验证回执、幂等和恢复；290项真实PG专项通过。当前仍是合成业务，人工金标未完成。

## 性能优化的负向结果

情境：检索需要本地向量和重排，重复问题有相同证据。任务：减少重复推理，同时保证权限和证据一致。行动：建立含身份、版本、模型和参数的签名缓存，并对48个冻结查询比较冷/暖条件。结果：暖缓存检索p95约680到321ms，冷缓存约885ms；不能用它宣传最终回答整体更快，也没有证明端到端质量非劣效。

## 用失败对照检验多Agent

情境：模块和单测通过不代表真实模型能完成复合办理。任务：公平比较单/多Agent。行动：保持资料、工具、权限和审批一致，增加相同决策模型的多Agent对照，并分开正向办理与正确拒绝。结果：12例中A1为10、统一模型多Agent5、当前角色6；写草稿参数不一致和保守拦截仍存在。保留失败比声称架构天然提升更能说明工程判断。

## 交付与恢复

情境：旧容器配置不能证明新环境可启动。任务：从空卷初始化并验证恢复。行动：修复账号密码落盘顺序，运行第二组空环境，备份数据库、检查点、原文件和任务附件并逐项比对。结果：33表27,697行及110文件恢复一致；真实Worker、问答与重启读取通过。远程CI尚未执行，没有公开部署记录。
''')
    if final:
        recording=read('.local/portfolio/recording.json')
        assert recording['completed'] and not any(r.get('status')=='recording_error' for r in recording['cases'])
        assert any(r.get('business_completed') for r in recording['cases'])
    print(json.dumps({'portfolio_docs_generated':True,'final_demo_required':final,'unverified_upstream_metrics_removed':True}))


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--final',action='store_true');main(p.parse_args().final)
