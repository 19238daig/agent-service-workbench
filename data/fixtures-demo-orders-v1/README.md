# 固定订单业务样例 v1

`orders.json` 包含 14 张虚构订单：customer-a 12 张、customer-b 2 张。由 AI 编写，供业务规则与工程验收使用，不对应真实客户、支付或退款，不是人工评测金标准，也不作为 RAG 文档。

参考时刻为 `2026-11-14T00:00:00+00:00`，规则为 `synthetic-shop-refund-v1`。每条包含完整/明确缺失的订单事实、场景标签和该参考时刻的预期结果。线上使用当前服务端时间，时限会正常流逝。

`manifest.json` 固定记录数与文件 SHA-256。入库时将 owner_login 映射到已存在的本机认证用户，只插入缺失记录，保留已有编辑；发现 ID/归属冲突则终止事务。不会修改原有 200 张演示订单。

根目录执行 `python -m smart_cs.order_fixtures check` 校验，`python -m smart_cs.order_fixtures seed` 增量入库。详情见 [第八步实施记录](../../docs/implementation-history/08-orders.md)。
