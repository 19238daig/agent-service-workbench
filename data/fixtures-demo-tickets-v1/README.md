# 固定工单业务样例 v1

权威种子定义位于 [ticket_fixtures.py](../../src/smart_cs/ticket_fixtures.py)，所有样例均为虚构业务记录，不是真实用户请求或人工金标准，不进入 RAG 知识库。

| 工单 | 账号 | 初始状态/版本 | 事件 |
| --- | --- | --- | --- |
| TK-20261114-9A0001 | customer-a | created / 2，分派给 support | 登记、分派 |
| TK-20261114-9A0002 | customer-a | processing / 3，分派给 support | 登记、分派、开始处理 |
| TK-20261114-9B0001 | customer-b | created / 1，未分派 | 登记 |

种子将账号名映射到本机已有认证用户 ID，关联的订单必须属于对应用户；不创建或改派现有账号。重复运行保留已有状态和事件，ID/归属/来源冲突时终止事务。固定初始时间为 2026-11-14 06:00 UTC，每个后续初始事件相隔一秒，来源标记为 synthetic_ticket_fixture_v1。

根目录执行 `python -m smart_cs.ticket_fixtures seed` 可增量插入，日常启动也会执行该种子。实际记录请在登录后通过 `/api/tickets`、`/api/support/tickets` 和事件接口查看。详情见 [第九步实施记录](../../docs/implementation-history/09-tickets.md)。
