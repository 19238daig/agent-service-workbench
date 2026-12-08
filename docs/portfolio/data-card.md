# 项目数据卡

下表记录作品集阶段的历史快照。当前公开索引、真实离线数据和换版验证见[客服数据来源审查与更新](../data-audit-and-setup.md)。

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
