# 第24步：专用 Reranker 配置与 B2/B3 消融

实施日期：2026-11-16。本步复用本机已有 `bge-reranker-v2-m3`，增加专用适配器、模型身份绑定、候选与证据预算、截断审计及可复现对照；没有下载新权重或训练新模型。第25步的模型调用与缓存性能优化尚未执行。

## 实现

原先知识 Agent 已经调用本地重排服务，但固定取20个候选、最多3条证据，模型推理固定512 token。本步将它整理为独立的 `CrossEncoderReranker`：

| 文件 | 职责 |
| --- | --- |
| `src/smart_cs/retrieval/reranking.py` | 严格配置、身份契约、分数校验、预算、异常与权限复核 |
| `src/smart_cs/retrieval/resources/rerank_profile.json` | 验证集选择后冻结的本机部署配置 |
| `scripts/local_reranker_server.py` | 保留原接口，新增 `/identity`、`/rerank/v2` 与截断审计 |
| `src/smart_cs/memory/bge_memory.py` | 向知识 Agent 提供配置化候选数、证据数及重排入口 |
| `src/smart_cs/agents/knowledge_rag.py` | 使用实际预算，结果记录本轮重排配置 |
| `src/smart_cs/persistence/conversations.py` | 将重排配置纳入任务上下文指纹 |
| `scripts/evaluate_reranker.py` | 验证选参、冻结测试与纯向量控制 |
| `scripts/verify_reranking.py`、`tests/test_reranking.py` | 实际PostgreSQL隔离与契约专项 |
| `scripts/check_reranker.py` | 对受影响路径做独立进程回归，保留先前里程碑报告 |

模型仍以本地 Transformers、CUDA和FP16推理，batch size为4。输入沿用既有的“章节 + 换行 + 正文”，不把参考答案、标签或评测证据组加入模型输入。输出是浮点logit经sigmoid后的相关性分数，不是校准过的答案置信度。

身份契约记录本地权重、模型配置、tokenizer文件的SHA256，以及服务代码、Torch/Transformers版本、device、dtype、归一化与截断规则。本次身份为 `b9bbf3bbff77db5a38b46635dbc5dac83ca8ad0f2be7c65f0347ebbc34dbfd7b`，详见 `.local/reranker/model-identity.json`。身份与本机运行环境绑定，迁移环境后应重新确认模型与推理契约，不按模型同名自动放行。

推理前后检查身份，返回的分数数目、有限值、0–1范围、截断长度、batch和切片数量均需匹配。响应无效、超时或身份变化时终止当前问答，不静默改用原始候选生成答案。服务同时保留旧 `/rerank` 和 `/tokenize`，保持原入库及健康探测兼容。

进入模型前和推理后均重新校验候选的当前权限、文档版本、原文与活动索引。相同ID去重，内容冲突则拒绝；并列分数按切片ID稳定排序。最终证据仍经过原文锚点和独立支持审查。显式关闭重排也必须通过权限和引用校验。

本步不迁移数据库，不重建或切换向量索引，不改用户 `.env`，不覆盖第22、23步结果。重排参数、启用状态或身份变化会改变任务上下文指纹，旧未完成任务不能复用先前的政策证据继续办理；历史和检查点仍保留。

## 评测协议

沿用 `agent-eval-v2` 冻结候选及既有547向量活动索引；业务日期固定为第22、23步的 `2026-11-15`。250条问题适用检索，其中200条可答、50条不可答；另外50条生成控制不计入本步组件评测。

验证集有30条检索问题，其中12条可答、5个正例组，18条不可答。只在这30条选择参数并冻结决策，随后测量172条开发划分问题和48条冻结测试问题。开发划分在本步作为选参后描述性复核，不根据其结果再次调参。测试正例32条，负例16条。候选标签仍待用户独立人工复核，不能称为人工金标准或全新独立盲测。

候选网格为10/20个候选、3/5条最终证据、256/512 token，共8组重排配置；另设3/5条原顺序证据的关闭重排控制。batch固定4，阈值沿用根目录既有 `RAG_RERANK_MIN_SCORE=0.10`，本步不调阈值。

排序目标依次为验证集分组证据Recall、逐条证据Recall、MRR，然后优先较小的证据、候选与截断预算。部署变更门槛在测试前确定：相对原纯向量重排配置，验证最终证据Recall至少增加0.01，分组Recall和Hit不下降，MRR下降不超过0.02，重排客户端p95不超过1500ms；否则保留原配置。

B3用于测量“固定B2混合召回 + 专用重排”。固定B2的词典、权重、支路候选和原始前20名，不根据测试结果再调BM25/RRF。B3与B2使用相同的最终证据上限，单独报告重排前后排序指标和阈值过滤后最终证据覆盖。

纯向量控制同时比较原线上配置与本步验证选中的配置。它们用于判断当前默认路径是否值得调整，不把纯向量结果冒充B3。检索模式仍默认dense，hybrid保留显式入口。

## 测试前冻结的配置

| 路径 | 候选数 | 最终证据上限 | 截断长度 | 阈值 | batch |
| --- | ---: | ---: | ---: | ---: | ---: |
| 原纯向量重排 | 20 | 3 | 512 | 0.10 | 4 |
| B3混合召回实验 | 10 | 3 | 256 | 0.10 | 4 |
| 本步纯向量部署配置 | 20 | 5 | 256 | 0.10 | 4 |

验证集原纯向量配置最终证据Recall为0.7500，新配置为0.7917；分组Recall为0.7500→0.7750，MRR均为0.8333。新配置重排客户端p95为187.88ms，原配置为198.32ms，满足预定部署门槛。

这个验证收益伴随证据上限3→5。两者的重排前5名Recall均为0.7917，不能将最终证据覆盖增加全部归因于更强的排序模型。验证查询平均实际证据数为1.0667→1.5333，正文字符数为274.20→385.97；均值含无证据负例，不等价于每条回答的上下文长度或Token成本。

## 结果与证据

冻结测试包含48条查询，其中32条正例、14个正例组。相同模板和来源的表达相关，32条不能看作32个独立业务实验。

| 冻结测试 | 排名Recall@5，未按阈值过滤 | 最终证据Recall | 最终证据MRR | 实际证据数均值 | 正文字符均值 |
| --- | ---: | ---: | ---: | ---: | ---: |
| B2混合，无重排，最多3条证据 | 0.6875 | 0.6875 | 0.4844 | 3.0000 | 408.79 |
| B3混合，10候选/3证据/256 | 0.8125 | 0.6250 | 0.5156 | 1.4792 | 215.52 |
| 原纯向量重排，20/3/512 | 0.8438 | 0.6563 | 0.5260 | 1.5417 | 252.69 |
| 新纯向量重排，20/5/256 | 0.8438 | 0.6875 | 0.5339 | 2.3125 | 339.65 |

B3排序改善没有转化为最终证据覆盖收益。既有0.10阈值过滤后，最终覆盖低于B2，保留2条改善、4条退步的测试记录。因此不将hybrid设为默认，不声称B3全面优于B2。不能根据本次测试失败项回头调整阈值。

纯向量新配置按验证集预定规则部署，测试最终证据Recall增加3.125个百分点；排序Recall@5与原配置相同。实际上下文更多，因此这个结果不能包装为“换模型后排序能力提高”，也不能直接推导生成正确率或Token成本改善。

| 实际完整检索流水线，48次查询 | p50 | p95 |
| --- | ---: | ---: |
| B2 | 524.51ms | 601.74ms |
| B3 | 725.60ms | 827.04ms |
| 原纯向量重排 | 400.16ms | 507.10ms |
| 新纯向量重排 | 371.92ms | 447.84ms |

B3相对B2的配对新增耗时p50为194.63ms、p95为325.28ms；B3重排及查询后复核阶段p50为165.87ms、p95为256.60ms。B3测试输入共480对，20对在256 token处被截断。所有数值均为本机组件实验，不代表生产流量。

选参后开发划分的156条正例：B2/B3排名Recall@5为0.8013/0.8814，最终证据Recall为0.6763/0.7949；新纯向量配置最终证据Recall为0.8558。这些描述性结果没有用于再次选参，不能替代冻结测试结果。

真实聊天接入保留两次结果：宽泛的七日退货问题因模型输出未通过既有证据格式校验而澄清；明确的自动续费问题成功回答，1处原文引用可通过鉴权接口打开。两次均经过实际意图路由、知识Agent和合规流程，未申请、审批或执行业务动作，不据此计算问答成功率。

完整冻结测试指标、延迟与失败样例由本步验收报告列出：

- `.local/reranker/development-run.json`：测试前声明的网格、门槛与条件。
- `.local/reranker/selection.json`：验证结果、冻结时刻、部署决策与配置哈希。
- `.local/reranker/validation/`：全部参数的逐条候选、分数、截断记录。
- `.local/reranker/train/`：冻结参数后的开发划分记录。
- `.local/reranker/test/`：冻结测试的B2、B3、原纯向量和新纯向量对照。
- `.local/reranker/comparison.json`、`B3-report.md`、`failure-review.md`：完整指标、耗时和改善/退步样例。
- `.local/reranker/postgresql-verification.json`：21项真实PostgreSQL专项。
- `.local/reranker/backend-verification.json`：受影响后端路径回归，明确跳过项；不冒充新增全量测试。
- `.local/reranker/live-integration.json`、`final-acceptance.json`：实际模型接入、配置、数据和索引保留核对。
- `.local/reranker/live-citation-integration.json`：补充明确问题的回答与引用核对，首轮澄清结果没有被覆盖。

指标区分排名Recall@3/@5与最终上下文证据Recall。后者使用阈值过滤后实际交给生成器的证据，而非取满指定条数后的理论覆盖。不可答问题的“空证据”只作为组件诊断，不等于正确拒答。没有执行B3答案生成质量、引用正确率或四Agent业务成功率评测。

延迟使用同进程、预热GPU、每条问题交替反转完整流水线执行顺序；B2与B3各自实际检索，不用离线缓存排名代替在线耗时。配对差值另取分位数，不能用两个分位数直接相减。服务记录截断前的query-passage token总长及被截断的对数。Embedding服务缓存和机器负载未受控，不能解释为生产吞吐或冷启动结果。

## 运行与回退

根目录虚拟环境中的命令：

```powershell
# 真实PostgreSQL专项：临时角色和schema，检查公共业务表未被修改。
.\.venv\Scripts\python.exe scripts/verify_reranking.py

# 首次实验；已有冻结选择或报告时拒绝覆盖。
.\.venv\Scripts\python.exe scripts/evaluate_reranker.py tune
.\.venv\Scripts\python.exe scripts/evaluate_reranker.py compare

# 本步回归；保留第23步已有结果。
.\.venv\Scripts\python.exe scripts/check_reranker.py

# 实际接入会调用配置的真实问答模型。
.\.venv\Scripts\python.exe scripts/accept_reranker_live.py
.\.venv\Scripts\python.exe scripts/finalize_reranker.py
```

`rerank_profile.json`固定候选、证据、截断、batch及预期身份；根目录已有 `RAG_RERANK_MIN_SCORE` 优先于资源中的阈值。本次两处均为0.10。`RAG_RERANK_ENABLED=false`是显式消融入口，重启后生效，不取消原文引用和权限保护；分数不能单独决定答案可信。

原配置保存在 `.local/reranker/legacy-profile.json`。需要回退时将其作为资源配置恢复并重启服务，检索模式保持dense；历史实验文件保留。后续修改配置应另建实验并重新验证，不覆盖本次冻结结果。

参考：[BGE官方Reranker文档](https://bge-model.com/bge/bge_reranker_v2.html)、[BAAI模型卡](https://huggingface.co/BAAI/bge-reranker-v2-m3)。
