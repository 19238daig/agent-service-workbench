# 真实演示与复现

## 2026-12-07 补充演示（2:59，旧版深绿界面）

> 注：本页 `demo-0*.png` 与视频是 2026-12-07 历史版本录制素材；当前版本浅色界面截图见仓库根目录 README。

[演示视频](demo-aftercare.mp4) · 截图：[登录](demo-01-login.png) · [工作台](demo-02-workspace.png) · [政策](demo-03-policy.png) · [订单](demo-04-order.png) · [退款草稿](demo-05-refund.png) · [协作面板](demo-06-workflow.png)

覆盖：登录 → 政策提问 → 订单查询 → 退款草稿 → Agent 协作面板。视频由真实浏览器操作录制后放慢到 2:59，无剪辑、无 Mock。政策问题本轮返回“资料中没有足够依据”，保留为**证据不足时不编造**的演示，不声称这次 RAG 回答成功；退款只到待确认草稿，没有执行资金退款。

## 历史演示

独立交付数据库与18000端口，新建合成账号；原8000服务和原业务记录保留。视频为1440×900 WebM，原速、无剪切，同名VTT为字幕。账号在创建页面前经API登录，密码不进入画面；没有请求Mock、伪造消息或预填成功回执。

| 内容 | 时长 | 本机文件 |
| --- | ---: | --- |
| 恢复后证据不足，停止写入 | 36.3秒 | [视频](../../.local/portfolio/01-checkpoint-recovery-and-confirmation.webm) / [字幕](../../.local/portfolio/01-checkpoint-recovery-and-confirmation.vtt) |
| 人工示例：处理中→解决→关闭 | 7.5秒 | [视频](../../.local/portfolio/02-manual-ticket-resolved-and-closed.webm) / [字幕](../../.local/portfolio/02-manual-ticket-resolved-and-closed.vtt) |
| 跨用户订单拒绝 | 17.4秒 | [视频](../../.local/portfolio/03-foreign-order-refusal.webm) / [字幕](../../.local/portfolio/03-foreign-order-refusal.vtt) |
| Agent登记、明确确认、回执与幂等 | 40.2秒 | [视频](../../.local/portfolio/04-agent-registration-and-consent.webm) / [字幕](../../.local/portfolio/04-agent-registration-and-consent.vtt) |
| 真实RAG及引用正文 | 28.6秒 | [视频](../../.local/portfolio/05-rag-and-original-citation.webm) / [字幕](../../.local/portfolio/05-rag-and-original-citation.vtt) |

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
