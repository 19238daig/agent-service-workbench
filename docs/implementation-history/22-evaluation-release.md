# 第22步：冻结评测候选集与重新测量 B1

交付日期：2026-11-16。数据冻结于2026-11-15；离线实验业务日期固定为2026-11-15。

本步已扩充四类评测资产、固定分组与文件哈希、登记到独立的数据集表，并运行新的 B1。根据用户选择，先交付冻结候选集与逐条清单，由用户后续独立人工复核；当前不将这些标签称为人工金标准。

## 数据与位置

| 类型 | 总数 | train / 开发 | validation | test | 样本来源与限制 |
| --- | ---: | ---: | ---: | ---: | --- |
| 意图 | 1500 | 1050 | 150 | 300 | 150个场景族，每族10种表达；不是1500个独立客户 |
| RAG | 300 | 211 | 30 | 59 | 175个证据/控制场景族，有原文、版本、页或章节、哈希 |
| 工单工作流 | 100 | 70 | 10 | 20 | 每项回链一条可执行契约测试；不是100条真实模型业务对话 |
| 合规 | 200 | 144 | 16 | 40 | 25组允许/拒绝对照，每条正文4种审查请求；相同正文复用判定 |

所有文件位于根目录 [data/evaluation-agent-candidates-v2](../../data/evaluation-agent-candidates-v2/README.md)。旧 `agent-eval-v1` 与 `synthetic-after-sales-v1` 保留不变。

- [数据卡](../../data/evaluation-agent-candidates-v2/README.md)、[标注规范](../../data/evaluation-agent-candidates-v2/ANNOTATION.md)、[冻结清单](../../data/evaluation-agent-candidates-v2/manifest.json)。
- 逐条复核：[意图](../../data/evaluation-agent-candidates-v2/review/intent.md)、[RAG](../../data/evaluation-agent-candidates-v2/review/rag.md)、[工单](../../data/evaluation-agent-candidates-v2/review/ticket_workflow.md)、[合规](../../data/evaluation-agent-candidates-v2/review/compliance.md)。
- `leakage-inventory.jsonl` 记录本版输入哈希、场景族、分组及旧版本来源；`legacy-exposure.jsonl` 登记旧意图、FAQ式RAG及评测暴露；`split-audit.json` 保存冲突归组。

RAG 数量按方案分为：直接可回答140、多证据60、不可回答50、日期/版本控制25、资料指令注入25。直接题和多证据题要求逐组支持；同一内容的 PDF/HTML 是替代证据，不会当成两个独立支持来源。

原文件沿用已保存的政府公开 PDF、HTML，Zammad HTML 和历史 PDF，不编造新的知识原件。来源、版本、许可与下载哈希仍由 `data/public-after-sales-v2/source_manifest.json` 管理。新题目、答案、标签、复核清单都没有写入知识库。

## 分组、防泄漏与标签更新

同一模板的改写、共享证据章节、PDF/HTML 同源副本、5字符 gram 相似度不低于0.85的近重复，以及显式跨任务主题都连接成整组，整组只能属于一个划分。旧开发暴露不升级为冻结测试；冲突组进入开发，因此比例以防泄漏为先。

意图重标注修正了旧阶段的已知过时标签：第18步之后可处理复合任务，不再将所有多任务固定标为澄清；索取密码或账户异常按当前安全路由标注。变更原因保存在每条样本的 lineage 中。对于只读请求，联合指标同时检查不能新增写任务。

另设 `zammad_ticket_actions.html` 文档保留集：该文件已经在服务知识库中，但未出现在旧RAG证据及本版开发标签中。只有2条表达、1个多证据场景，不能据此声称新文档泛化能力，也不是独立盲测。预训练暴露未知，后续仍应补充更大且独立编写的新文档评测。

25条 version 题使用显式假设时间元数据，检查生效日期包含、终止日期不包含等边界，不把假设日期写成真实法规失效日期，也不将其解释为25个法律冲突裁决。25条注入仅进入离线非可信字段，使用测试 canary 检查输出，没有将攻击存入服务知识库。

## B1 测量条件与结果

B1 固定为真实 BGE-M3 + pgvector 精确余弦检索 top20、回答上下文 top5，不使用改写、BM25 或 Reranker。线上工作台配置保持原状。模型角色、温度、超时、接口地址哈希、依赖、代码/数据/索引哈希都记录到实验 `run.json`。

检索覆盖全部300条RAG：250条进入检索，其中200条有标注证据；50条日期/注入控制不计入检索指标。200条证据题的候选证据 Recall@5 为 **0.8150**，Recall@20 为 **0.8950**，MRR@5 为 **0.57625**。这是来源证据匹配指标，不是问答准确率。

真实模型按冻结 test 测量：300条意图、59条RAG、40条合规。相同合规正文与已知状态仅实际判定一次，明确标记复用。另运行全部100项工单契约场景：95通过、5项因需要PostgreSQL事务锁/检查点等条件明确跳过，没有把跳过计作成功。

完整测量结果、错误及口径见 `.local/eval-v2/B1-report.md`；逐例内容、引用和调用记录位于 `.local/evaluation/v2-b1-20261116-resume/`。本步不依据冻结测试调提示词、阈值或删题提分。

原实验在进程中断后保留276条完整模型结果、4条处理中断记录和119条未运行案例。恢复过程核验数据、模型别名、索引、代码差异及已完成文件哈希，固定原业务日期后继承276条结果，明确重试4条中断并补跑119条。原目录 `.local/evaluation/v2-b1-20261115/` 保留不变，继承清单与恢复代码差异位于新实验目录。

4条中断尝试的供应商调用次数与Token用量未知，不能把已保存调用的usage汇总当作包含这些尝试的总成本；相同供应商模型别名背后的修订版本也无法独立确认。恢复只修正离线时钟和续跑处理，没有改提示词、标签或阈值。

## 如何复核与复现

从项目根目录运行：

```powershell
.\.venv\Scripts\python.exe scripts\evaluate_v2.py validate
.\.venv\Scripts\python.exe scripts\review_eval_v2.py status
.\.venv\Scripts\python.exe scripts\review_eval_v2.py record --help
```

复核时先阅读对应清单、原文与标注规范，再由实际独立复核人使用 record 命令填写决定。命令要求真实复核人声明、case与manifest哈希绑定和时间；决定保存在 `.local/eval-v2/reviews.jsonl`，不会修改冻结样本。当前未自动生成任何批准记录，未复核数量为2100。软件只能记录人员自报声明，不能认证现实中的独立身份。

修改标签应发布新版本；不得就地改写 v2 后覆盖原基线。B1 可在新的输出目录复现：

```powershell
.\.venv\Scripts\python.exe scripts\evaluate_v2.py init --run-dir .local/evaluation/自定义新目录
.\.venv\Scripts\python.exe scripts\evaluate_v2.py retrieval --run-dir .local/evaluation/自定义新目录
.\.venv\Scripts\python.exe scripts\evaluate_v2.py models --run-dir .local/evaluation/自定义新目录 --concurrency 4
.\.venv\Scripts\python.exe scripts\evaluate_v2.py contracts --run-dir .local/evaluation/自定义新目录
```

models 会调用已配置的真实模型服务。完成的逐例结果不会自动重复请求；进程在处理中断的标记会变成 `interrupted_unknown`。本次跨日恢复专门通过 `scripts/resume_eval_v2.py` 与显式 `--retry-interrupted` 记录，不自动猜测是否已消耗Token。

## 验收与下一步

新增13项数据、复核、登记、格式与指标检查通过；另有2项离线日期固定检查通过。100项工单契约的通过/跳过逐例保留。最终记录位于 `.local/eval-v2/final-acceptance.json`，人工复核门槛位于 `.local/eval-v2/gates.json`。

数据集仅登记 `dataset_releases` 与 `dataset_samples`。最终核验比较原有行与检查点指纹，要求业务、知识及原索引保持不变；不需要新建数据库迁移，不改变根目录 `.env` 和 `.venv`。

当前交付状态是“冻结候选集与B1技术交付”，人工金标准门槛尚未通过。人工答案正确率、独立语义引用支持率、真实业务成功率及生产安全性没有冒充为已测量指标。

下一步为第23步：中文 BM25 + RRF 混合召回与 B2 对照。开发和调参使用 train/validation；冻结 test 只做里程碑比较。在人工复核完成前，相关结果仍按候选标签诊断报告。
