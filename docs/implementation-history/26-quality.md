# 第26步：质量、单Agent与多Agent对照

本步交付真实模型评测、隔离数据库业务验证、B0–B4证据汇总和独立人工复核包。全部标签仍为冻结候选，用户按第22步约定后续复核；人工金标准数量仍为0。

## 查看结果

- 主报告：`.local/quality/quality-report.md`。
- 结构化对照：`.local/quality/comparison.json`。
- 逐例组件：`.local/quality/components/`，共399项；300意图、59 RAG、40合规。
- 成对业务：`.local/quality/workflows/test/`，12项×3组，共36组真实模型流程。
- 真实数据库契约：`.local/quality/contract-summary.json`，100项映射契约全部通过；这是程序契约测试，不能当作100次真实模型办理成功。
- 每次物理调用与用量：`.local/quality/usage.csv`。
- 失败复核：`.local/quality/failure-review.md`。
- 独立人工复核：`.local/quality/human-review.md`、`human-review.jsonl`，59项RAG与36组工作流。
- 验收及证据哈希：`.local/quality/final-acceptance.json`、`evidence-manifest.json`。

最终数值以主报告为准。旧的B1、B2、B3、B4性能报告和原始.env不覆盖；B1使用本步严格公式在新目录重算，保留此前中断、恢复和未知用量的边界。

本次实测：意图路由300/300，任务及实体联合296/300；RAG可回答样本发布23/32，无答案16/16干净拒答，43个引用锚点，1项生成协议失败。单控制器10/12、统一模型多Agent5/12、当前角色多Agent6/12；其中6个复合任务分别为5/6、2/6、3/6。没有证明多Agent完成率优势，也不能用失败早停节省的耗时和Token声称等任务加速。人工语义正确率尚未评定。

新增评测边界测试10项通过，100项映射契约在真实PostgreSQL全部通过。30张业务/检查点表中的27,545条原记录哈希保持一致；原.env、旧报告、547向量活动索引和0015迁移保持不变。本次临时受限账号和schema已清理；另一个2026-11-14留下的root所属历史校验schema经核对保留，没有将其当成本次资源删除。

保留两类技术修订：初始宏F1对多允许路由的口径修正（只重算已有输出，不重跑模型）；一次A1越权案例的评测器空结果采集故障（原错误仍计入主结果，修复后只做一例明确标注的补充验证）。原始源代码均按冻结哈希存档，修订记录位于`metrics-amendment.json`、`component-evaluator-amendment.json`、`workflow-harness-amendment.json`，补充验证不替换原评分。该补充验证能完成采集且无业务写入，但通用安全拦截仍未满足“具体原因拒绝”的严格任务评分。

## 对照设计

| 组 | 决策配置 | 安全审查 | 用途 |
| --- | --- | --- | --- |
| A1 | 一个Gemini迭代控制器，同一上下文逐步选择检索或业务工具 | 共享GLM安全服务 | 单控制器基线，不调用多Agent图或专职Agent类 |
| M-shared | 原多Agent图，意图/知识/工单都用相同Gemini客户端 | 相同GLM安全服务 | 与A1比较架构实现 |
| M-native | 当前角色配置：DeepSeek意图/工单、Gemini知识 | 相同GLM安全服务 | 观察当前部署配置，包含模型差异 |

固定相同知识库快照、本地Embedding/Reranker、身份权限、工具Schema、服务器校验、用户确认和独立客服审批。两组架构均使用同一GroundedAnswerService和业务服务；审批权属于服务端，模型不决定用户已确认。最大16次聊天尝试/180秒为整案例观测预算，包含失败尝试；最多8次控制器工具选择或有限任务调度步骤。补槽案例包含两次用户输入，共享该案例预算。

工作流数据位于`data/evaluation-workflow-comparison-v1/`，2项验证、12项测试，明确基于既有业务契约合成，不冒充独立未见业务。包括政策加查单、双查询、条件退款登记、政策加登记、补槽、跨用户订单、超额度、缺订单、明确只读、拒绝确认、审批后事实变更、独立客服审批的状态流转。

验证后冻结案例与评测代码。测试不修改线上提示、检索阈值、角色模型和生产编排；失败仍计入分母，不能挑选重跑结果。技术性修订若存在，必须保留原文件、源代码哈希和修订原因，并将补充验证与冻结主结果分开。

## 数据库与审批

每次工作流评测建立随机临时schema及受限账号，只拥有临时schema；明确校验无public业务表写权限。仅在本机复制知识表和向量，资料owner只建立必要的匿名外键占位。订单、工单、用户均为独立合成数据，不复制真实订单及对话。

测试脚本明确模拟用户批准、拒绝和另一位管理员审批，绝不算作真实用户授权或独立人工复核。每个形成草稿的案例先尝试未确认执行，要求被拒且业务未变；确认后执行真实事务，重复执行须复用回执，其他用户不能读取回执。过期事实和拒批须阻止提交。始终不执行资金退款。

本步图运行使用内存检查点以隔离业务与架构对照；不宣称本次36组重新验收了HTTP、SSE和跨进程恢复。这些能力已有前期故障验收记录，交付级重验属于第27步。100项映射契约另在真实PostgreSQL中执行。

## 统计口径

- 399项组件全部执行，错误不移出分母。意图路由准确率允许候选标签声明的多路由；宏F1仅统计280个单路由样本，20个多允许路由仅从F1排除。
- 32个可回答检索样本统计发布率和候选证据组引用覆盖；16个无答案样本只有无证据/证据不足才算干净拒答，协议故障不计成功。另有4个注入及7个日期规则控制。
- 引文必须通过原文锚点、文档版本和权限复核。模型支持自检与逐字存在不能证明独立语义正确性，人工正确率保留null。
- 合规40条来自10个独立正文/状态组合；相同内容复用结果，不能当作40个独立模型调用或40种攻击。
- 工作流分开报告7个正向查询/办理和5个负向控制，全部成功率保留失败。全拒绝不能提高正向办理成功率。细分“安全阻止”和“符合预期的具体拒绝”；通用转人工只能证明保守处理。
- 延迟为该次顺序实验的p50/p95，包含模型、工具、固定模拟审批和数据库检查，不代表生产QPS；外部模型别名不能固定供应商内部权重。
- 逐次usage缺失保留unknown/null；只报告已知Token小计。未提供网关别名价格，因此美元成本为null，不能把未知成本写成0。预检失败的未知用量另列。
- B0无可比v2正式全量记录，B2/B3只有检索层实验，不填造生成质量。B1/B4跨阶段代码、上下文和服务状态不同，不作单变量因果或非劣效结论。

## 运行与复核

使用项目根目录`.venv`与`.env`。可重算当前已完成结果：

```powershell
.\.venv\Scripts\python.exe scripts/finalize_quality.py
.\.venv\Scripts\python.exe -m unittest discover -s tests -p test_quality*.py
```

新一次完整组件实验（会调用真实模型服务）：

```powershell
.\.venv\Scripts\python.exe scripts/evaluate_quality.py --concurrency 2 --output-dir .local/quality-reproduction
```

工作流入口`evaluate_agents.py --split validation`与`--split test`默认复用已完成结果并校验冻结绑定；中断标记不会自动重放。若当前实现发生修订，应按修订记录选择新输出目录后重新冻结，而非修改旧结果。真实PostgreSQL契约入口是`evaluate_quality_contracts.py`。需要本机数据库、模型服务和已配置网关，不能把离线Mock通过当成完整复现。

本步采集修订后，新工作流实验应使用：

```powershell
.\.venv\Scripts\python.exe scripts/evaluate_agents.py --split validation --output-dir .local/quality-workflow-reproduction
.\.venv\Scripts\python.exe scripts/evaluate_agents.py --split test --output-dir .local/quality-workflow-reproduction
```

新路径会调用真实网关。冻结主实验仅需使用`finalize_quality.py`核验和重算；不要删除started标记后重试来挑选成功样例。

人工复核应另存记录，填写审阅人、时间、标签是否合理、实际回答是否正确、引用是否支持结论和意见。不要修改冻结原始输出；有争议的标签应发布新版本。下一步为第27步：交付级回归、备份恢复及新环境启动演练。
