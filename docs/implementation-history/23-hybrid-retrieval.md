# 第23步：中文 BM25、RRF 与 B1/B2 对照

实施日期：2026-11-16。范围对应实施方案第23步；第24步的专用 Reranker 消融尚未执行。

已实现可切换的中文混合召回，并完成冻结候选上的对照。验证集未达到预先约定的召回提升门槛，测试集还出现下降，因此线上默认继续使用 `dense`。`hybrid` 保留为显式实验入口。本次没有获得“混合召回提升准确率”的结论，简历中不能据此填写提升幅度。

## 实现与调用链

```mermaid
flowchart TD
    Q[问题 + 服务端身份 + 业务日期] --> M{检索模式}
    M -->|dense 默认| D[原精确向量检索 B1]
    M -->|hybrid 实验| V[当前活动索引内的可见有效切片]
    V --> E[本地 bge-m3 向量距离排名]
    V --> T[中文分词 + 本次可见语料 BM25]
    E --> R[加权 RRF 合并 / 去重 / 截取]
    T --> R
    R --> A[再次检查权限、版本、索引和日期]
    D --> K[证据候选]
    A --> K
    K --> API[证据检索 API：停止于此]
    K --> RR[知识 Agent：已有本地重排序]
    RR --> G[结构化生成 + 原文锚点 + 支持审查]
```

四个业务 Agent 的职责与调度关系不变。本步扩展知识检索 Agent 使用的检索层，并更新影响未完成任务缓存的检索配置指纹。

代码入口：

| 文件 | 职责 |
| --- | --- |
| `src/smart_cs/retrieval/lexical.py` | 可复现中文分词、可见语料快照与 BM25 |
| `src/smart_cs/retrieval/hybrid.py` | 参数契约、加权 RRF、模式工厂、查询后复核 |
| `src/smart_cs/retrieval/resources/` | 业务词典、停用词、已冻结参数 |
| `src/smart_cs/memory/bge_memory.py` | 知识 Agent 的检索入口，保留已有重排与引用复核 |
| `src/smart_cs/schemas/retrieval.py` | API 检索模式与审计信息 |
| `src/smart_cs/persistence/conversations.py` | 混合模式及参数变化使旧任务上下文缓存失效 |
| `scripts/evaluate_hybrid.py` | 开发/验证选参、冻结测试对照与逐条记录 |
| `scripts/accept_hybrid_live.py` | 本地 HTTP 与真实知识 Agent 接入验收 |
| `scripts/finalize_hybrid.py` | 汇总验收、冻结输入与旧数据保留核对 |
| `scripts/verify_hybrid_regressions.py` | 保持冻结测试文件原文，用受控时钟复核超时场景及受影响的评测模块 |

## 分词、算法与容量边界

新增依赖锁定为 `jieba==0.42.1`、`rank-bm25==0.2.2`，同时更新根目录依赖、Worker 依赖及包资源声明。分词使用 search 模式、关闭 HMM、NFKC 归一化和英文 casefold，保留数字及带点、横线、下划线的英文标识。停用词保留“不”“未”等否定信息。自定义词典来自既有业务契约及公开资料标题，没有根据测试集失败项补词。

每次查询记录分词器版本、默认词典哈希、自定义词典哈希、停用词哈希、文本拼接规则和参数哈希。分词器身份 SHA256 为 `4d44d994ff64bbcebfc7ea2ca5356e9292fae76e332bc2ea794f2871e8d919a1`。

实现明确使用 `rank_bm25.BM25Plus(delta=0)`，IDF 为 `log((N+1)/df)`，不是该包的 BM25Okapi。稀疏支路只给实际含查询词的切片排名。每个切片按标题、章节和正文建立词项；每个支路先去重，排名从1开始，合并后按总分及切片ID稳定排序。

融合公式：`dense_weight/(rrf_k+dense_rank) + (1-dense_weight)/(rrf_k+bm25_rank)`；未进入某支路的候选在该项贡献为0。原余弦分数、BM25分数、RRF分数和支路排名分别保留。它们均不代表答案可信度，不能作为绕过证据支持审查的依据。

BM25 语料先按账号权限、当前活动索引、资料状态、有效日期、版本家族及集合过滤，再统计词频和排名。受限文档不会进入其他用户的 IDF 或排名。查询后再次检查权限与资料；索引或业务日期在查询期间变化会拒绝本次结果。没有跨用户语料或结果缓存，只有不可变分词器单例。

这是当前小型知识库的应用侧实现，每次查询重新建立可见语料快照，限制为50,000块和32MiB切片正文，超限明确失败。此限制不是内存占用上限，标题、Python对象及词项索引另有开销。不宣称适用于大规模并发；后续如引入持久稀疏索引，必须继续保证权限过滤发生在统计与排名之前。

本步不新增数据库表或迁移，不重建或切换向量索引。继续使用既有活动索引 `dense-v1-65ba87aeb7f78af757f93232b5824275a24745fd`，共547个向量。

## 评测条件与选择规则

沿用第22步 `agent-eval-v2`，manifest SHA256 为 `77be458f63963ab8dde4c72179d0239ef622758e5718d455b0cb3b41ae2d6c39`。该版本仍是待用户独立人工复核的候选集，2100条跨任务候选不能解释为2100个独立真实客户样本。

对照固定第22步 B1 的知识索引、Embedding 身份、原始切片及业务日期 `2026-11-15`。原B1的检索、Embedding、模型客户端、版本策略与证据生成核心文件保持哈希一致；250条适用检索问题的原B1前20名切片顺序逐条一致。没有把评测题目或标签导入知识库。

本步 B1/B2 均为检索组件比较：没有查询改写、没有重排序、没有生成模型调用。300条RAG候选中250条适用检索，含200条可答与50条不可答；另外50条日期/资料指令等生成控制不计入检索指标。不可答问题参与运行，但不计正例 Recall、Hit、MRR，也不能由此推导拒答准确率。

只在开发与验证划分计算24组参数：`k1={1.2,1.5}`、`b={0.5,0.75}`、`dense_weight={0.25,0.5,0.75}`、`rrf_k={20,60}`，每支路候选20。先按验证集分组Recall、逐条Recall、MRR及保守默认值顺序选择；启用门槛在测试前确定为：验证Recall@5至少增加0.01、分组Recall及Hit不下降、MRR下降不超过0.02。

选中参数：`k1=1.5, b=0.75, dense_weight=0.5, rrf_k=60, candidate_k=20`。验证正例只有12条、5个组，统计证据有限；其Recall没有提升，因此在读取测试结果前已决定默认保留 `dense`。随后固定参数完成测试，不再根据测试结果调整词典或参数。

## 实测结果

Recall@5按每个正例所需证据组的覆盖比例取平均；Hit@5为至少命中一组证据的比例，MRR@5使用首个相关证据的倒数排名。模板变体存在依赖，逐条均值不等于独立样本的统计显著性。

| 划分 / 正例数 | B1 Recall@5 | B2 Recall@5 | B1 Recall@20 | B2 Recall@20 | B1 MRR@5 | B2 MRR@5 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 开发 / 156 | 0.8205 | 0.8013 | 0.9038 | 0.9103 | 0.5625 | 0.5271 |
| 验证 / 12 | 0.7500 | 0.7500 | 0.8333 | 0.7917 | 0.5833 | 0.6667 |
| 冻结测试 / 32 | 0.8125 | 0.6875 | 0.8750 | 0.8750 | 0.6406 | 0.4844 |
| 全部 / 200 | 0.8150 | 0.7800 | 0.8950 | 0.8975 | 0.5763 | 0.5287 |

全部正例 Hit@5：B1为0.8700，B2为0.8200；测试正例 Hit@5分别为0.8125和0.6875。全量汇总包含用于选参的开发/验证数据，只作为描述，不作为独立泛化结果。

在预先定义的“含至少3字符英文标识、数字或中文条款编号”切片中，共56条正例，Recall@5从0.5536降至0.3750；其中测试16条从0.6250降至0.5000。该切片没有证明精确词收益，也不等价于对所有精确业务词的独立人工标注。

按逐条Recall@5变化，全部正例中10条改善、14条退步，均完整保留ID与逐条排名。当前只能确认融合后排序发生了负向变化；分词、混合语言、长法规段落或权重是否是根因还需独立诊断，不能当作已证实原因。

48条测试查询以同进程、每条交替执行B1/B2的方式计时，预热分词器，但计入每次查询的可见语料快照构建：

| 延迟 | B1 | B2 | 每对查询增加值 |
| --- | ---: | ---: | ---: |
| p50 | 186.19ms | 514.88ms | 323.91ms |
| p95 | 220.89ms | 618.37ms | 414.34ms |

增加值是配对差值的分位数，不能通过上表两列分位数相减推算。Embedding服务缓存未受控，结果不是冷启动或生产负载测试。

## 使用与回退

根目录 `.env` 的 `RAG_RETRIEVAL_MODE=dense` 为默认；未设置时也使用dense。本次没有更改用户的 `.env`。显式设为 `hybrid` 并重启后，知识 Agent 将使用混合召回，再经过原有本地 `bge-reranker-v2-m3` 和生成支持审查。回退时改为 `dense` 并重启。重排是否值得启用由第24步另做消融，本次单条真实Agent接入验证不能替代效果评测。

已登录的 `POST /api/knowledge/search` 可传 `mode: "hybrid"` 或 `mode: "dense"`，省略则跟随服务配置。返回 `search`、索引与日期、切片证据以及混合模式的 `retrieval` 审计信息，响应禁止缓存。该接口只读，不创建工单或审批。

在根目录虚拟环境执行：

```powershell
# 首次实验使用；已有冻结结果时拒绝覆盖，不能继续对测试集调参。
.\.venv\Scripts\python.exe scripts/evaluate_hybrid.py tune
.\.venv\Scripts\python.exe scripts/evaluate_hybrid.py compare

# 接入验收会调用已配置的真实模型；不写业务数据。
.\.venv\Scripts\python.exe scripts/accept_hybrid_live.py

# 受影响模块的回归与最终完整性核对。
.\.venv\Scripts\python.exe scripts/verify_hybrid_regressions.py
.\.venv\Scripts\python.exe scripts/finalize_hybrid.py
```

评测脚本当前固定输出到 `.local/hybrid`。后续新实验应先明确新假设、独立输出目录和版本绑定，不删除或覆盖当前记录。本次结果无需重跑模型即可查看。

## 交付与验收入口

- `.local/hybrid/selection.json`：测试前冻结参数、验证结果及部署门槛。
- `.local/hybrid/comparison.json`：完整指标、切片、延迟、改善/退步ID。
- `.local/hybrid/development/` 与 `test/`：逐条排名、证据组评分与审计。
- `.local/hybrid/B2-report.md`、`failure-review.md`：便于阅读的对照与人工复核入口。
- `.local/hybrid/postgresql-verification.json`：15项真实PostgreSQL专项，覆盖权限、版本、撤权及索引切换。
- `.local/hybrid/live-integration.json`：两个账号的真实接口与单条知识Agent调用。
- `.local/hybrid/final-acceptance.json`：技术验收、依赖一致性、旧数据与检查点核对。
- `.local/checks/backend.json`：本步完成后的全量后端测试结果；跳过项目与实际PostgreSQL专项分别报告。
- `.local/hybrid/backend-verification.json`：全量模块与受影响模块重跑的合并记录。原始超时失败及临时测试文件改动触发的冻结校验失败保留；测试文件已逐字节恢复，受控时钟运行器执行原测试体和断言，不修改清单或生产超时逻辑。

本步验收区分“功能与隔离检查通过”和“质量提升门槛通过”：后者为否，默认保留B1。人工复核仍由用户后续完成，不冒充金标准；本步没有测量B2生成答案准确率或四Agent端到端成功率。

算法与接口参考：[jieba](https://github.com/fxsjy/jieba)、[rank_bm25](https://github.com/dorianbrown/rank_bm25)、[pgvector混合检索说明](https://github.com/pgvector/pgvector#hybrid-search)。
