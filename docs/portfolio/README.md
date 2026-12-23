# 智能客服Agent项目展示包

定位：大模型应用 / Agent 开发方向的智能客服多智能体系统。Python/FastAPI 后端、React/TypeScript 前端，四类 Agent、可追溯 RAG、受审批保护的本地演示工单与持久化恢复。

## 阅读顺序

1. [可直接采用的简历条目](resume.md)：不填造任职、日期、用户规模或业务收益。
2. [架构](../architecture.md)和[Agent编排](../agent-orchestration.md)：与当前执行节点一致，Supervisor与审批不算额外模型Agent。
3. [证据与指标](evidence.md)：每个数字有原始报告及哈希；失败和未知成本不补成0。
4. [数据卡](data-card.md)：网上原始PDF/HTML、合成业务数据、候选评测和人工金标分开说明。
5. [项目范围与贡献](contributions.md)：能力矩阵、MIT 与资料许可、可核对证据与边界。
6. [演示脚本](demo-runbook.md)与[2:59 演示视频](demo-aftercare.mp4)：真实界面、合成账号、服务故障后的检查点恢复、确认写入与越权拒绝。
7. 评测与实验：[Agent Benchmark](agent-benchmark.md) · [端到端 Benchmark](agent-e2e-benchmark.md) · [LlamaIndex 后端](llamaindex-rag.md) · [Prompt 注册表](prompt-registry.md) · [MCP Server](mcp-server.md) · [检索实验](retrieval-ann.md) · [可观测性](observability.md)。
8. [面试核对](../interview/project-qa.md)和[STAR叙述](../interview/star-method.md)。

视频及私有原始证据位于项目根目录.local/portfolio/；它们不会自动发布。公开前只选择核验过的合成演示片段、脱敏截图和本目录，不复制.env、账号文件、数据库dump或原始附件。

当前不声称生产可用、真实支付、真实客服流量、独立人工金标准、模型微调或多Agent必然优于单Agent。第26步的失败与第27步远程CI未运行的事实继续保留。
