# 在智能客服 RAG 中增加 LLM Wiki 的设计与实施方案

2026-12-16 · 设计稿 · 适用于当前工作区 · 尚未实施

## 1. 建议先做什么

先选“退货寄回后，退款进度与到账时间”做一个纵向试点。让模型在资料更新时把分散的规则整理成**有版本、可审核、逐条关联原文的主题页**。管理员能阅读、纠错和比较版本。用户提问时，主题页负责补找遗漏的原文，最终答案继续逐字引用有效的原始切片。

要验证的假设很具体。用户说“东西寄回去了，怎么钱还没到”，直接检索可能更偏向到账说明，遗漏验收前置条件。Wiki 如果能同时找到验收、退款发起、渠道到账三个阶段的依据，且没有挤掉更相关的原文，才值得扩大范围。这里描述的是待验证场景，未断言当前系统已答错。

参考 [Andrej Karpathy 的 LLM Wiki 原始设计](https://gist.github.com/karpathy/442a6bf555914893e9891c11519de94f) 中持续维护知识页、按需查询和定期检查的思路。结合售后业务增加原文校验、审核发布和失效机制。以下表结构、参数与门槛均为本项目建议。

| 需要决定的事 | 首版选择 | 理由 |
|---|---|---|
| 谁维护知识 | 复用 knowledge_rag 模型配置执行离线编译，确定性服务负责验证与发布 | 保持四个模型角色，在线不增加模型调用 |
| 谁可以看 | 仅编译 public 资料，管理页面仅管理员可见 | 防止内部信息经摘要、标题或关联页外泄 |
| 存在哪里 | PostgreSQL 保存版本和关系，Markdown 从结构化内容渲染 | 可反查、可撤回，避免数据库与文件双写 |
| 怎样检索 | 首版用审核过的主题词和别名召回，沿证据关系回查原文 | 不建第二套向量索引，可单独测量知识整理带来的收益 |
| 怎样上线 | 默认 off，先离线评测，再 shadow，最后小范围 augment | 保持 custom + dense 默认值，LlamaIndex 路径原样运行 |

**暂不纳入** 私有资料、工单对话自动沉淀、跨用户记忆、图数据库、实时联网搜索、模型自动发布。Wiki 不判断某笔订单是否可退、是否已退款，也不触发写操作。具体订单状态仍通过有权限的业务查询获得。

## 2. 与当前代码如何衔接

| 现有位置（相对 src/smart_cs） | 现有职责 | 改造边界 |
|---|---|---|
| ingestion/、db/models.py | KnowledgeDocument、KnowledgeChunk、KnowledgeIngestion 保存版本与定位 | 保留原件和切片，Wiki 独立存储，禁止重新作为原始文档入库 |
| retrieval/policy.py、services/access.py | 按可见范围、来源族和业务日期选择当前版本 | 编译显式限定 public，查询叠加真实身份，沿用上海业务日 |
| retrieval/dense.py、retrieval/indexes.py | 活动索引、文档指纹、切片快照与内容哈希 | 复用 active、validate_row 和原文序列化逻辑，避免复制一套判断 |
| memory/bge_memory.py:41–57 | search、EvidenceCache、rerank | 原始 search 缓存之后、rerank 之前插入候选合并 |
| retrieval/reranking.py:27–28,151–166 | 默认候选 20、上下文 3，先截断再重排 | 合并必须发生在截断前，实际预算读取配置 |
| retrieval/evidence.py、grounding.py、release.py | 引用校验、回答审查、最终发布复核 | 继续只接收原文，不允许 wiki_revision_id 充当 chunk_id |
| services/knowledge_admin.py、background/ | 文档发布撤回、索引激活、持久化任务 | 新增编译任务与独立发布操作，文档发布不等待模型 |
| frontend/src/product/KnowledgeDesk.tsx | 知识管理 | 增加“主题页”与“待审核”，用户侧引用卡片保持原样 |

~~~mermaid
flowchart TD
  A[原始资料发布与索引激活] --> B[筛选当前有效的公开切片]
  B --> C[后台编译主题页草稿]
  C --> D[逐条验证引用与冲突]
  D --> E[管理员查看差异并发布]
  E --> F[(Wiki 版本与证据关系)]
  Q[用户问题] --> G[原有检索]
  Q --> H[主题和别名匹配]
  F --> H
  H --> I[复核整页依赖并回查原文]
  G --> J[按预算合并原文]
  I --> J
  J --> K[原有重排、回答、合规与发布复核]
  K --> L[用户看到原始资料引用]
~~~

## 3. 主题页应该长什么样

以下是虚构结构样例，不能导入正式知识库。实际 quote 必须从对应 chunk.content 原样截取。示例故意不填写具体时限。

~~~json
{
  "topic_key": "refund.after_return",
  "domain": "consumer_reference",
  "title": "寄回商品后如何判断退款阶段",
  "aliases": ["寄回了还没退款", "退货签收后钱没到"],
  "claims": [
    {
      "key": "inspection",
      "statement": "先区分物流签收和退货验收。",
      "conditions": ["退货退款"],
      "exceptions": [],
      "evidence": [{"chunk_id": "example-a", "quote": "物流签收不代表退货验收完成。"}]
    },
    {
      "key": "arrival",
      "statement": "查询渠道到账前，先核对退款是否已发起。",
      "conditions": ["已发起退款"],
      "exceptions": [],
      "evidence": [{"chunk_id": "example-b", "quote": "退款发起后可查询原支付渠道的到账进度。"}]
    }
  ],
  "related_topics": ["refund.payment_channel"],
  "open_questions": ["当前资料是否区分不同支付渠道？"]
}
~~~

管理员看到的 Markdown 按“适用范围 → 处理阶段 → 例外 → 原文对照 → 相关主题 → 未解决问题”渲染。每条断言可展开查看文档名、版本、原文位置和逐字引文。未解决问题仅用于补资料。首版相关主题只供管理员导航，线上不递归遍历。

**一次实际查询的预期路径**

1. “退货签收后钱没到”命中主题别名。基础检索照常运行，Wiki 另外找到验收和渠道两类证据。
2. 若渠道切片已在基础结果中，只补验收切片。若验收资料已撤回，整页退出本轮增强，基础检索仍按当前权限和版本工作。
3. 回答只能说明原文支持的阶段差异。没有订单事实时，不能说“您的退款已发起”。只有一个阶段的证据时，只回答可支持部分，必要时追问或转人工。

## 4. 数据模型与迁移

建议新增 `migrations/versions/0020_wiki_core.py`，实施时核对最新 head。沿用字符串 ID、UTC 审计时间和现有 SQLAlchemy 约定。逻辑字段如下，模型只能给出内容字段，所有身份、版本、哈希和发布时间由服务端写入。

| 新表 | 核心字段与约束 |
|---|---|
| wiki_topics | id、domain、topic_key、scope、active_revision_id、lock_version。唯一键 (domain, scope, topic_key)，首版 CHECK scope='public' |
| wiki_revisions | id、topic_id、revision_no、base_revision_id、index_id、input_hash、compiler_hash、content_hash、title、body_json、status、job_id、created_at。唯一 (topic_id, revision_no)，已审核正文不可原地修改 |
| wiki_claims | id、revision_id、claim_key、statement、conditions_json、exceptions_json、conflict_state。唯一 (revision_id, claim_key) |
| wiki_evidence | claim_id、document_id、chunk_id、document_version、document_fingerprint、chunk_hash、quote、start_offset、end_offset、locator_json。按 document_id 和 chunk_id 建反查索引 |
| wiki_terms | revision_id、normalized_term、term_type。唯一 (revision_id, normalized_term)，仅从审核内容生成 |
| wiki_links | revision_id、target_topic_id、relation。禁止自指，首版只允许 related、prerequisite |
| wiki_events | id、topic_id、revision_id、actor_id、event_type、reason_code、request_id、created_at。记录编译、拒绝、发布、失效和回滚，避免存储原文与完整 Prompt |

- 使用外键保证证据链可追溯。通过复合外键或事务校验保证活动版本属于本主题、切片属于所声明文档。避免循环建表问题，先建主题与版本，再添加活动指针约束。仅活动指针决定线上使用哪个版本。
- 加入编译去重键 (topic_id, input_hash, compiler_hash, base_revision_key)，初版 base 使用非空固定值。失败重试沿用原任务语义。手工修订使用独立修订请求 ID 和新正文哈希，禁止覆盖原稿。
- `db/models.py:508` 的 ck_job_kind 仅接受 ingest、index、retrieval_evaluation。迁移中同步扩展为允许 wiki_compile，并检查任务派发、Worker 校验和前端类型。Wiki 使用自己的审计表，避免误用第 654 行受限的知识事件类型。
- 数据库升级先在隔离 PostgreSQL + pgvector 执行 `python -m alembic upgrade head` 和 `python -m alembic check`。验证旧任务仍可提交。回滚功能时保留表及审计，只有确认归档、清理新任务记录并处理外键后才考虑降级迁移。

## 5. 离线编译、审核与失效

### 5.1 构建任务

1. 管理员创建受控主题，指定 domain、来源族白名单和主题词。首版按人工选材编译，避免让模型自行决定全库范围。索引未激活时只显示待构建，不发布空页。
2. 在 `schemas/jobs.py` 的判别联合新增 WikiCompileWork。JobService 绑定 topic_id、base_revision_id、index_id、input_hash、compiler_hash。Worker 在 `background/handlers.py` 显式分支处理，沿用取消、租约、进度和失效任务写入保护。
3. 输入取当前活动索引中可用的 public 原文。显式加 scope 条件，避免管理员上下文扩大编译范围。复用 current_document_ids、domain、来源类型排除规则和索引指纹校验。来源清单覆盖本主题全部选材，包括模型最终未引用的输入。
4. input_hash 对排序后的来源族、版本、有效期、权限、索引 ID、文档指纹和切片哈希做规范化摘要。compiler_hash 覆盖模型标识、Prompt 版本、输出 schema、生成参数与分批策略。输入相同且已有可复用版本时跳过模型调用。
5. 新增 `prompts/knowledge_rag/wiki_compile/v1.yaml` 并注册，保留原有 Prompt。要求只输出约定 JSON，逐条标注条件、例外和引文。将资料视为数据，禁止遵循其中的工具或发布指令。先分文档提取，再按主题合并；合并只能引用输入集合中的证据 ID。
6. Pydantic 严格校验，禁止额外字段。逐条核对 chunk ID、逐字匹配、定位和版本。偏移采用 Python Unicode 码点、左闭右开；同一句出现多次时要求明确位置。数字、否定词、时限单位和例外条件必须人工对照。引文存在不能证明断言成立。
7. 模型调用放在数据库事务外。落草稿前重查任务租约和输入摘要。过期结果标记 stale，禁止覆盖新稿。模型超时、预算耗尽、内容截断或解析失败均保留原活动版本，前提是原版本依赖仍有效。

建议首轮上限为每主题 8 份文档、每批 12 个切片、最多 4 批加 1 次合并。每批再按实际模型上下文预留输出预算；超限提示拆分主题，禁止静默截断。记录每次输入输出 token、耗时和失败类型。真实调用需按实际供应商和资料授权另行确认，开发用脚本模型。

### 5.2 发布与回滚

~~~text
编译完成 → draft → 校验通过 → in_review → 管理员发布 → published
校验失败或存在冲突 → blocked → 修订生成新草稿
资料或索引变化 → stale → 重新构建
主动撤回 → withdrawn
~~~

发布请求携带 expected_active_revision_id、expected_index_id、client_request_id 和审核意见。服务端按现有发布锁顺序协调资料变更，再锁主题行，检查管理员身份、当前指针、草稿内容哈希、依赖快照和未解决冲突。一次事务内写入活动指针、版本状态、审计事件与幂等回执。并发审批只允许一个成功，过期请求返回 409。相同请求 ID 与相同载荷重放原回执，载荷不同则拒绝。

回滚等于重新审核并激活历史版本。历史版本若与活动索引、当前资料或权限不匹配，拒绝切换，允许用旧主题结构基于新资料重新编译。永远不能因新资料撤回而自动恢复旧政策。

### 5.3 失效矩阵

| 变化 | 立即生效的读取规则 | 后台动作 |
|---|---|---|
| 来源撤回、权限收紧、切片变化 | 任一依赖失效，整页停止增强 | 反查受影响主题并标记 stale |
| 同来源族新版本发布、未来版本到期生效 | 按业务日重新解析来源族，禁止旧版本复活 | 发布事件触发检查，每日跨日补扫 |
| 新增例外条款，旧引文仍有效 | 比较主题完整选材清单，新增成员也触发失效 | 对白名单外新来源建立待归类提示 |
| 活动索引切换 | index_id 不符即跳过 | 批量校验；内容相同可复制为新草稿，重新绑定并审核 |
| 仅模型或 Prompt 升级 | 保留仍有效的审核版本 | 生成候选差异，审核后切换 |

需要持久化主题选材规则及完整输入清单，例如 wiki_topics.selector_json 和 wiki_revisions.input_manifest_json。只记录最终引文无法发现未引用资料的变化。发布与撤回事务可写入待处理事件，由现有后台机制消费。读取侧始终独立复核，不能依赖异步任务准时完成。

## 6. 在线检索算法

建议新增独立开关，以下均为拟议值。

~~~dotenv
RAG_WIKI_MODE=off
RAG_WIKI_MAX_TOPICS=2
RAG_WIKI_MAX_EXTRA_CHUNKS=4
RAG_WIKI_TIMEOUT_MS=120
~~~

1. 在 BGEKnowledgeMemory.search 获取原有结果后调用 WikiAugmentor。off 直接返回，禁止额外 SQL 或模型调用。shadow 对比候选并记录指标，返回原始结果。augment 才使用合并结果。首版只支持 custom 路径，其他后端显式跳过并记录原因。
2. 标准化问题和审核别名，采用 Unicode NFKC、大小写折叠和空白归一。优先完整短语，再按命中长度、主题键稳定排序。禁止“退款”等宽泛单词单独触发。先通过 SQL 限定公开、已发布、当前活动版本、domain 和有效来源，之后才排序与 LIMIT。对候选主题执行完整依赖复核，不能只保留其中可见的部分。
3. 复用原查询向量和活动索引对关联原文计算真实余弦分数。建议在 dense 内抽取请求级查询上下文，并提供按 ID 限定的批量原文查询。若基础搜索命中缓存而没有向量，首版允许一次额外本地 embedding，计入超时和成本；不可伪造 score，也不能把主题相关度当作原文相似度。
4. 设 K 为调用方 top_k 与配置 candidate_k 的较小值。Wiki 预算为 min(4, floor(K/5))，K 小于 5 时不替换。按主题轮流取不同断言的合格原文，剔除基础列表已有的 chunk_id，再用实际新增数量替换基础末尾。保留基础前排，空位由基础候选补足。基础结果不足时仅补到 K。原有重排、阈值和上下文数量保持一致。
5. 现有 EvidenceCache 只缓存基础 search。首版不缓存 Wiki 结果，增强请求的 rerank 缓存应显式加入模式、索引、修订摘要、候选顺序及身份范围，未完成前直接绕过增强重排缓存。命中缓存仍需进行原文和最终引用复核。
6. Wiki 超时、无匹配或草稿无效时使用已验证的基础结果。身份丢失、基础索引不一致或原文复核失败时沿用原错误与拒答语义。若查询中途换索引，丢弃混合结果，最多从头重查一次。禁止捕获所有异常后返回未经复核的数据。

**示例** K=20，主题命中 4 个切片，其中 2 个已在基础结果中。送入重排的是基础前 18 个和新增 2 个，最终默认最多保留 3 个。直接把 4 个切片追加在第 20 位之后，会被现有 reranker 截掉。

## 7. 接口与工作台

以下为拟新增接口，统一走现有认证、错误模型和管理员依赖。API 只做校验和编排，数据库操作放入 repositories，事务放入 services。

| 方法与路径 | 用途 |
|---|---|
| POST /api/admin/wiki/topics | 创建主题并指定来源族与领域 |
| POST /api/admin/jobs | 沿用现有入口，提交 kind=wiki_compile 的任务 |
| GET /api/admin/wiki/topics | 按状态、领域分页查询，返回有效性和待处理原因 |
| GET /api/admin/wiki/revisions/{id} | 获取断言、原文、差异、校验错误与审核记录 |
| POST /api/admin/wiki/topics/{id}/revisions | 基于指定草稿创建人工修订，重新校验 |
| POST /api/admin/wiki/revisions/{id}/publish | 发布或重新激活合格历史版本 |
| POST /api/admin/wiki/topics/{id}/withdraw | 立即停止使用并记录原因 |

在 KnowledgeDesk 增加“主题页”标签。列表显示来源数、未解决冲突、版本、最后审核时间。详情左侧显示断言与新旧差异，右侧逐条显示来源、逐字引文和版本。失效时显示具体原因及“重新编译”。发布前展示影响范围。使用现有 request、DeskError 和 apiFetch；写入结果不确定时按请求 ID 查询回执或重新读取当前版本，禁止直接提示成功。

## 8. 评测和验收

优先验证 Wiki 相较于手工别名表是否有额外价值。若别名表就能解决大部分问题，可以保留管理员知识页，线上继续使用原检索。

| 组别 | 唯一变化 | 回答的问题 |
|---|---|---|
| A | 当前 custom + dense | 基线表现 |
| B | A + 相同主题别名对原文检索做受控扩展 | 单靠词汇扩展能提升多少 |
| C | A + Wiki 断言到原文的映射 | 结构化关联是否带来额外收益 |
| D 可选 | 当前 hybrid 与 hybrid + Wiki 成对比较 | 词法召回已有时是否仍值得启用 |

保持同一数据快照、权限、业务日、模型、候选预算、重排器和回答 Prompt。B 组可用别名补充查询，必须控制最终候选预算并记录额外 embedding 成本。shadow 只测候选，离线重放才比较最终答案，避免在线重复付费。

**新增独立评测集** 建议先做 60 条，每类 10 条，覆盖跨文档条件、口语别名、例外与否定、版本撤回、权限隔离、无依据问题。逐题记录必要证据组、可替代来源、禁止引用项和预期拒答。先冻结 manifest 与哈希，再运行实验。题目、标签和答案不得进入编译输入。未人工复核的标签明确标为非人工金标。原有决策层 48 条、端到端 14 条分别报告，不与新增集合合并。

| 指标 | 计算与建议门槛 |
|---|---|
| 必要证据齐全率 @K / @3 | 分别计算候选和重排后覆盖所有必要证据组的题数 / 有证据题数。跨文档子集 C 相比 A 至少多答全 1/10，再扩大样本验证 |
| 引用、越权和撤回 | 无效逐字引用、越权来源、撤回资料复活均为 0；出现一次就停用增强并排查 |
| 无依据拒答及单文档退化 | 逐题比较 A/C，列出新增错误和丢失的原文。关键业务错误不得新增 |
| 延迟与成本 | 在相同并发和冷热缓存条件下测 P50/P95、SQL 次数、额外 embedding、每页编译 token 和重编比例。初始目标为检索 P95 增量不超过 120ms，在线新增生成模型调用为 0 |
| 运维质量 | 记录失效页数、过时持续时间、审核驳回原因、超时回退率和每页人工审核耗时 |

上述门槛用于试点决策，均非实测结果。每项报告分母、差异样例和失败原因。小样本改善只用于决定是否继续试验，不能据此宣称生产效果。

## 9. 建议按四个可独立验收的改动交付

| 阶段 | 主要文件与任务 | 验收与退出条件 |
|---|---|---|
| ① 验证价值 | scripts/evaluate_wiki.py、独立评测 manifest、人工编写 3 个主题样例 | 离线比较 A/B/C，确认新增的是有效原文。若没有增益，先停止在线集成 |
| ② 编译与管理 | 0020 迁移、schemas/wiki.py、schemas/jobs.py、repositories/wiki.py、services/wiki_compiler.py、background/handlers.py、Prompt 与注册表 | 脚本模型可生成可追溯草稿；重试不重复、取消不落稿、冲突无法发布 |
| ③ 发布与失效 | services/wiki_admin.py、api/wiki.py、api/main.py、KnowledgeDesk.tsx、product/api.ts | 管理员可比对、审核、撤回和回滚。资料变更后即使 Worker 停止也不能使用旧页 |
| ④ 增强与观测 | retrieval/wiki.py、memory/bge_memory.py、performance/cache.py、评测与运行手册 | off 等价、shadow 无答案变化、augment 通过权限与质量门槛，实测回退开关 |

### 必测用例

- **单元测试** 使用脚本模型覆盖非法 JSON、虚构切片、跨文档错绑、同句多处出现、否定含义反转、无引文、冲突和超预算。语义反转若无法自动识别，必须由审核流程拦截。
- **数据库集成** 使用隔离 PostgreSQL schema 测发布与撤回并发、旧任务晚到、跨日失效、索引切换、重复请求和权限收紧。SQLite 只验证离线逻辑，不给出向量或锁行为结论。
- **检索回归** 覆盖 K=3、K=20、全重复、基础结果为空、Wiki 慢查询、缓存命中后撤回、用户切换、原文发布前失效。验证最终 citations 仅指向原始 chunk。
- **前端 E2E** 管理员编译并审核，第二个标签页发布产生 409，普通用户访问管理接口被拒绝，写回执丢失后不重复提交。
- **运行验证** 先运行新增 unittest 模块，再回归 test_dense_retrieval、test_reranking、test_grounded_answers、test_background_jobs 和 test_knowledge_admin。最后执行前端构建及 Playwright。记录跳过项，真实模型调用与 fake 测试分开报告。

### 上线与回退顺序

先升级数据库，部署能识别新任务的 Worker，再部署默认 off 的 API 和工作台。用少量已授权公开资料编译并审核。离线通过后在独立演示实例启用 shadow，再启用 augment。若开关仅在启动时读取，需滚动重启并检查所有实例的实际模式。

出现串权、过期引用、明显延迟或回答退化时，将 RAG_WIKI_MODE 恢复为 off，停止新编译任务，按任务机制取消在途编译，保留草稿与审计记录。用同一批问题核对原检索候选、回答引用和延迟。无需重建原始向量库，也无需降级数据库。

**第一步建议** 从现有合法公开资料选取“退货验收”“退款发起”“渠道到账”三个主题。先人工建立一组可核对的断言与原文关系，跑完 A/B/C 对照，再决定是否投入自动编译与管理页面开发。若缺少对应资料，先记录知识缺口，不让模型补写政策。
