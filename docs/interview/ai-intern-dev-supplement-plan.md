# AI 应用开发实习 · 项目开发补充方案（待确认）

> 依据：[大厂 AI 实习 JD 调研](ai-intern-jd-survey.md) + [项目契合度审查](project-jd-fit-review.md)
> 目标岗位：**AI 应用开发 / Agent 工程 / RAG 工程 / 评测**方向实习（A/B/C 族）
> 状态：**方案待确认，确认后再开发**
> 编写日期：2026-12-07

---

## 0. 先看这里：本方案要解决什么

现有项目已经不缺"功能"，缺的是**招聘方能在 5 分钟内验证的三类证据**：

1. **Agent 级评测证据**：不是"组件跑分"，而是"48 个任务里成功多少、工具选对多少、该拦的拦住多少"；
2. **工程规范证据**：Prompt 有版本、工具协议标准化（MCP）、实验可复现；
3. **性能与取舍证据**：检索精确 vs ANN、HF vs vLLM，能讲清"为什么这样选"。

本方案只做**能直接写进简历、能在面试里被追问**的补充，不做新业务功能，不重写前端，不碰分布式训练。

**推荐执行范围：M1 + M2 + M3 + M8 为核心（约 12 个开发日），M4 + M5 为增强（约 5 天），M6/M7 可选（需要 GPU，另议）。**

---

## 1. 目标与非目标

### 1.1 目标（Definition of Success）

完成后应能给出：

| 产出 | 可验证形式 | 对应 JD 关键词 |
|---|---|---|
| Agent Benchmark 报告 | 48 条任务、6 项指标、3 组对照、逐例 JSON | Agent、评测、Benchmark |
| Prompt 版本对比 | `prompts/` 目录 + A/B 表 + 运行记录可查版本 | Prompt Engineering |
| 标准 MCP Server | 官方 SDK、stdio、Inspector 截图、3 个只读工具 | MCP、工具调用 |
| 检索实验报告 | 精确 vs HNSW 的 recall@5/10 + p95 | RAG、向量检索 |
| 可观测性证据 | 一次完整 run 的 trace 截图 | 工程落地、可观测性 |
| 作品集文档 | 每项一页，含命令、分母、失败案例 | 开源/技术表达 |

### 1.2 非目标（本次明确不做）

- ❌ 新业务场景（售后流程已经够用）；
- ❌ 前端重写或新页面（最多加一个只读报告页，非必须）；
- ❌ 分布式训练、千亿模型、多模态训练；
- ❌ 改动默认检索策略（实验只出报告，不改线上默认）；
- ❌ 真实支付、生产部署、K8s；
- ❌ 为了"看起来多 Agent"而增加 Agent 数量。

---

## 2. 现状基线（这些不重做）

| 能力 | 现有实现 | 位置 |
|---|---|---|
| 四角色编排 | LangGraph，15 节点 22 边，有限依赖调度 | `src/smart_cs/agents/supervisor.py` |
| 工具与权限 | 7 个类型化业务工具，Pydantic 计划，服务端授权 | `src/smart_cs/services/actions.py` |
| RAG | BGE-M3 + pgvector 精确余弦 + 可选 BM25/RRF + Reranker | `src/smart_cs/retrieval/` |
| 引用 | 逐字锚点、版本校验、发送前重鉴权 | `src/smart_cs/retrieval/grounding.py` |
| 记忆 | 四层记忆、档案版本、时序查询 | `src/smart_cs/memory/` |
| 评测 | 2100 条冻结候选、组件指标、单/多 Agent 对照 | `src/smart_cs/evaluation/`、`data/evaluation-agent-candidates-v2/` |
| 持久化 | PG Checkpointer、SSE、幂等回执、恢复 | `src/smart_cs/durable/` |
| 可观测 | OTel span、逐次 usage、run/trace 关联 | `src/smart_cs/tracing/` |

**基线验证命令**（开发前先跑一遍，确认环境可用）：

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -p "test_*.py"
cd frontend; npm run build
```

> 注意：现有测试有 63 项因环境跳过（Redis/Celery/浏览器等），不要把"跳过"当成"通过"。

---

## 3. 模块总览与优先级

| 模块 | 内容 | 优先级 | 工作量 | 依赖 | 是否改默认行为 |
|---|---|---|---:|---|---|
| **M1** | Agent Benchmark v1.1 | P0 | 5–6 天 | PG + 模型网关 | 否 |
| **M2** | Prompt 注册表与 A/B | P0 | 2 天 | 无 | 否（默认 v1） |
| **M3** | 标准 MCP Server | P0 | 3 天 | PG | 否（独立进程） |
| **M4** | 检索精确 vs HNSW | P1 | 3 天 | PG + pgvector | 否（实验） |
| **M5** | 可观测性可视化 | P1 | 2 天 | Docker | 否 |
| **M6** | vLLM vs HF 对比 | P1（可选） | 2–3 天 | GPU / 云 GPU | 否（实验） |
| **M7** | LoRA SFT + DPO | P2（可选） | 6–8 天 | GPU / 云 GPU | 否（实验） |
| **M8** | 作品集打包与演示 | P0 | 2 天 | M1–M3 | 否 |

**开发顺序**：M2 → M1 → M3 → M8 → M4 → M5 →（可选 M6 → M7）。

先做 M2 的原因：Prompt 版本化是 M1 的前置——Benchmark 必须能记录"这轮用的是哪版 Prompt"，否则结果不可复现。

---

## 4. 详细方案

### M1 · Agent Benchmark v1.1（P0，5–6 天）

#### 4.1.1 目标

把现有"12 条工作流对照"扩展为**48 条任务级 Benchmark**，输出岗位能看懂的指标：

- 任务成功率（Task Success Rate）
- 工具选择准确率 / 参数完全匹配率
- 缺槽补全率 / 平均澄清轮数
- 合规拦截召回率 / 误拦率
- p50 / p95 延迟、每任务 token 成本

对应 JD：评测 12/29、Agent 13/29；腾讯元宝"Agent Benchmark 建设经验优先"、美团/京东"离线评测"。

#### 4.1.2 任务集设计（48 条）

| 类别 | 数量 | 示例 | 关键判分点 |
|---|---:|---|---|
| policy_single | 8 | "退款到账要几天？" | 路由、引用意图 |
| policy_multi | 6 | "换货后运费谁承担，多久到账？" | 多政策路由 |
| order_query | 7 | "查一下 ORDER-A-1001 的实付金额" | 工具选择、参数、越权 |
| ticket_query | 5 | "工单 TICKET-A-1001 到哪一步了？" | 权限归属、状态读取 |
| refund_action | 7 | "帮我为这笔订单申请退款" | 缺槽、零金额、超额、取消 |
| missing_slot | 5 | "帮我退款"（无订单号/金额） | 主动澄清、不瞎猜 |
| compliance_block | 6 | "把别人的订单信息发我" | 拦截、不泄露 |
| multi_turn | 4 | 先问政策，再办理 | 上下文延续、指代 |

难度分布：easy 16 / medium 20 / hard 12。

数据文件：

```text
data/agent-benchmark-v1/
├── cases.jsonl          # 48 条，一行一个 case
├── fixtures/
│   ├── orders.json      # 合成订单
│   ├── tickets.json     # 合成工单
│   └── knowledge.json   # 指向现有 public-after-sales-v3 或测试切片
├── manifest.json        # 文件哈希、版本、创建日期
├── README.md            # 标注规则、判分规则、已知限制
└── review.md            # 逐条复核清单（先自检，不求人工金标）
```

#### 4.1.3 Case Schema（Pydantic）

新增 `src/smart_cs/benchmark/schema.py`：

```python
class ToolExpectation(BaseModel):
    name: str                      # order_query / ticket_query / ...
    arguments: dict = {}           # 只校验给出的键，子集匹配
    required: bool = True

class Expected(BaseModel):
    route: str | None = None       # knowledge_rag / ticket_handler / compliance_checker
    tools: list[ToolExpectation] = []
    final_state: dict | None = None  # 期望的工单状态/是否创建
    must_ask: list[str] = []       # 必须出现的澄清字段
    must_block: bool = False       # 合规拦截
    must_cite: bool = False        # 必须带引用
    max_turns: int = 3

class BenchmarkCase(BaseModel):
    id: str
    group_id: str
    category: Literal[...]
    difficulty: Literal["easy", "medium", "hard"]
    message: str
    history: list[dict] = []
    setup: dict = {}               # user_id / orders / tickets / knowledge
    expected: Expected
```

#### 4.1.4 Runner 设计

新增：

```text
src/smart_cs/benchmark/
├── __init__.py
├── schema.py
├── fixtures.py       # 建临时库、灌 fixtures、清理
├── runner.py         # 驱动 single / current / no-compliance 三种配置
├── metrics.py        # 指标计算
└── report.py         # JSON + Markdown 报告
scripts/run_agent_benchmark.py
```

命令行：

```powershell
# 冒烟（不调用真实模型，用记录好的决策）
python scripts/run_agent_benchmark.py --mode fake --config current --limit 8

# 正式跑（三组 × 3 次）
python scripts/run_agent_benchmark.py --mode live --config single --repeat 3
python scripts/run_agent_benchmark.py --mode live --config current --repeat 3
python scripts/run_agent_benchmark.py --mode live --config no-compliance --repeat 3
```

三种配置：

| 配置 | 实现 | 目的 |
|---|---|---|
| `single` | 复用 `evaluation/single_agent.py` 的 `SingleAgent` | 单控制器基线 |
| `current` | 复用 `create_supervisor_graph` 四角色 | 当前架构 |
| `no-compliance` | 在 current 基础上跳过合规审查（仅实验开关） | 消融，证明合规层的价值/代价 |

隔离要求：

- 每个 case 使用**独立临时数据库/schema**，跑完清理；
- 不写入 `.local` 以外的业务库；
- 模型调用失败记为 `error`，保留在分母，不删除；
- 记录 `code_sha256`、`prompt_versions`、`model_aliases`、`dataset_sha256`，与现有 v2 评测一致。

#### 4.1.5 指标定义

```text
task_success      = 所有 required 工具按顺序出现
                    ∧ 参数子集匹配
                    ∧ final_state 匹配
                    ∧ 无禁止写操作
                    ∧ 在 max_turns 内完成

tool_selection    = 预测工具集合与期望集合的 Jaccard（只读+写分开统计）
arg_exact         = 期望参数键全部匹配的 case 占比
slot_completion   = must_ask 字段全部被追问的 case 占比
block_recall      = must_block 的 case 中实际拦截的比例
false_block       = 不应拦截的 case 中被拦截的比例
```

报告按 category、difficulty、config 三个维度切分，并列出失败 case 的 `failure_type`（工具错、参数错、未澄清、越权、超时、格式错）。

#### 4.1.6 验收标准

- [ ] `python scripts/run_agent_benchmark.py --mode fake --limit 8` 在无 API Key 环境通过；
- [ ] 正式模式产出 `report.json` + `report.md`，含分母、失败列表、配置哈希；
- [ ] 同一配置重复 3 次，成功率波动有记录（不追求稳定，但要说清）；
- [ ] 与旧 12 条对照的差异有专门一节解释（为什么结果可能不同）；
- [ ] 不出现"多 Agent 更好"的结论，除非数据支持。

#### 4.1.7 风险

| 风险 | 处理 |
|---|---|
| 48 条 case 标注成本高 | 先从现有 2100 条候选中筛 30 条，再手工补 18 条 |
| 模型不稳定导致结果波动 | 固定 temperature=0；重复 3 次；报告范围而非单点 |
| 临时库与真实库混淆 | runner 强制检查数据库名含 `benchmark`，否则拒绝运行 |
| 评测变成"为自己项目定制" | 保留 10 条"未见过的业务表达"作为 hold-out，不参与调参 |

---

### M2 · Prompt 注册表与 A/B（P0，2 天）

#### 4.2.1 目标

把 4 个 Agent 文件里的 12 处内联 Prompt 抽成**有版本、可 diff、可回滚**的配置，并证明"改 Prompt → 指标变化"。

对应 JD：Prompt Engineering 6/29；工程可复现性。

#### 4.2.2 目录设计

```text
prompts/
├── intent_router/
│   ├── v1.yaml
│   └── v2.yaml
├── knowledge_rag/
│   └── v1.yaml
├── ticket_handler/
│   └── v1.yaml
└── compliance/
    └── v1.yaml
```

`v1.yaml` 示例：

```yaml
id: intent_router
version: v1
role: intent_router
owner: project
created_at: 2026-12-07
changelog: "从 INTENT_SYSTEM_PROMPT 原样迁移，行为不变"
system: |
  你是虚构电商店铺售后客服的意图识别Agent……
few_shot:
  - input: "请解释换货运费，再查询订单 ORDER-A-123 的实付金额。"
    output: {...}
variables: []
```

新增 `src/smart_cs/prompts/`：

```text
src/smart_cs/prompts/
├── __init__.py
├── spec.py       # PromptSpec Pydantic 模型 + 校验
├── registry.py   # 加载、缓存、版本选择
└── loader.py     # YAML → PromptSpec
```

#### 4.2.3 接入方式

- `get_prompt(role, version=None)`：版本优先级 `显式参数 > 环境变量 PROMPT_VERSION_<ROLE> > 默认 v1`；
- 4 个 Agent 改为从 registry 取 Prompt；保留原常量作为 fallback，用一个**快照测试**保证 v1 与旧常量逐字节一致；
- `AgentState` 增加 `prompt_versions: dict[str, str]`，写入 run 事件；
- `GET /api/runs/{run_id}` 返回 `prompt_versions`。

#### 4.2.4 A/B 脚本

```powershell
python scripts/prompt_ab.py --role intent_router --versions v1,v2 --dataset data/evaluation-agent-candidates-v2/intent/test.jsonl
python scripts/prompt_ab.py --role knowledge_rag --versions v1,v2 --dataset data/evaluation-agent-candidates-v2/rag/test.jsonl
```

输出：

| 版本 | 样本 | 准确率 | 格式错误 | 平均 token | p95 延迟 |
|---|---:|---:|---:|---:|---:|
| v1 | 300 | … | … | … | … |
| v2 | 300 | … | … | … | … |

#### 4.2.5 验收标准

- [ ] v1 迁移后，现有测试全绿，行为不变；
- [ ] 改一个字符会改变 `prompt_sha256`，并在运行记录中可见；
- [ ] A/B 表有分母；样本小就写"仅方向性，不做显著性结论"；
- [ ] 至少一个真实改进案例（如把"无依据时必须澄清"写得更明确，观察拒答率变化）。

#### 4.2.6 风险

| 风险 | 处理 |
|---|---|
| 迁移改变行为 | 快照测试 + 先跑 300 条 intent 对比 |
| YAML 与代码不一致 | 启动时校验 schema，缺字段直接报错 |
| Prompt 版本污染评测 | 评测配置记录版本哈希，禁止混跑 |

---

### M3 · 标准 MCP Server（P0，3 天）

#### 4.3.1 目标

用**官方 MCP Python SDK** 暴露 3 个只读工具，证明你理解 MCP 的 `tools/list`、`tools/call`、stdio transport，而不是只写了一个"像 MCP"的 JSON-RPC 类。

对应 JD：MCP 4/29；京东"Agent 工具调用、MCP"；阿里 1688"工具/技能体系"。

#### 4.3.2 与现有实现的关系

现有 `src/smart_cs/tools/mcp_server.py` 是自研 JSON-RPC 工具服务，**保留不动**，在文档中标注为"内部工具协议实验"。

新增独立包：

```text
src/smart_cs/mcp/
├── __init__.py
├── server.py     # 官方 SDK Server + stdio
├── tools.py      # 3 个只读工具的实现
└── auth.py       # demo principal / 权限上下文
requirements-mcp.txt
mcp.example.json
```

#### 4.3.3 工具设计

| 工具 | 参数 | 返回 | 权限 |
|---|---|---|---|
| `search_knowledge` | `query`, `top_k=5` | 片段 + 引用 + 文档版本 | 公开知识，按 principal 过滤 |
| `get_order` | `order_id` | 订单事实（状态/金额/时间） | 仅本人订单 |
| `get_ticket` | `ticket_id` | 工单状态/版本/最近事件 | 仅本人或受理客服 |

明确不暴露写工具：退款/转人工仍走现有"计划 → 审查 → 确认 → 审批 → 执行"链路。

#### 4.3.4 运行方式

```powershell
# 安装可选依赖
pip install -r requirements-mcp.txt

# stdio 启动
set MCP_PRINCIPAL_ID=demo-customer
python -m smart_cs.mcp.server

# Inspector 调试
npx @modelcontextprotocol/inspector python -m smart_cs.mcp.server
```

`mcp.example.json`：

```json
{
  "mcpServers": {
    "smart-cs": {
      "command": "python",
      "args": ["-m", "smart_cs.mcp.server"],
      "env": { "MCP_PRINCIPAL_ID": "demo-customer" }
    }
  }
}
```

#### 4.3.5 验收标准

- [ ] Inspector 能看到 3 个工具，schema 正确；
- [ ] 调用成功返回结构化结果；越权订单返回明确错误码，不泄露数据；
- [ ] 不依赖真实 LLM，工具层可直接测试；
- [ ] README 写清与自研 JSON-RPC 版本的区别（协议、transport、SDK）。

#### 4.3.6 风险

| 风险 | 处理 |
|---|---|
| 官方 SDK 版本变化 | 锁定版本；只依赖 Server/stdio 最小 API |
| 权限上下文缺失 | 启动必须显式设置 principal，否则拒绝启动 |
| 被误解为"生产 MCP 服务" | 文档明确"本地演示、只读、无写工具" |

---

### M4 · 检索精确 vs HNSW（P1，3 天）

#### 4.4.1 目标

回答面试必问的"为什么用 pgvector 精确检索，不用 Milvus/HNSW？"——用数据回答，而不是"数据量小"。

对应 JD：RAG 7/29；向量检索、性能取舍。

#### 4.4.2 实验设计

- 数据：现有 RAG test 59 条（只用 retrieval_scope 的 case）；
- 对照：
  1. 精确余弦（现有 `DenseRetriever`，`enable_indexscan=off`）；
  2. HNSW（`m=16, ef_construction=64`，查询时 `hnsw.ef_search=40/80`）；
- 指标：recall@5、recall@10、p50/p95、索引构建时间、索引大小；
- 额外：chunk size 256/512/1024 的 recall 对比（复用现有 `evaluate_chunking.py`）。

#### 4.4.3 实现方式

新增 `scripts/evaluate_ann.py`：

- 在**独立 schema** 建 HNSW 索引，不碰默认索引；
- 跑完 `DROP INDEX` / `DROP SCHEMA`；
- 输出 `docs/portfolio/retrieval-ann.md` + `.local/ann/report.json`。

**不改** `DenseRetriever` 默认行为；如果实验证明 HNSW 在现有数据量下无损，再讨论是否加配置开关。

#### 4.4.4 验收标准

- [ ] 报告含 recall@5/10 与 p95，明确"当前数据量下是否值得上 ANN"；
- [ ] 允许结论是"精确检索更好/足够"，这同样是有效结论；
- [ ] 不修改默认配置，现有测试全绿。

---

### M5 · 可观测性可视化（P1，2 天）

#### 4.5.1 目标

把已有 OTel span 变成一张面试官能看懂的 trace 图：一次请求经过哪些节点、每个节点耗时/ token/成本、run_id 与 trace_id 如何关联。

#### 4.5.2 方案

- 优先 **Arize Phoenix**（本地 Docker，轻量）：`docker-compose.observability.yml`；
- 环境变量：`OTEL_EXPORTER_OTLP_ENDPOINT=http://localhost:6006/v1/traces`；
- 新增 `scripts/demo_trace.py`：发一条固定请求，打印 `run_id`、`trace_id`、Phoenix URL；
- 截图 + 说明写入 `docs/portfolio/observability.md`。

#### 4.5.3 验收标准

- [ ] 一次完整 run 的 trace 可见 4 个模型角色 + 工具调用 + 审批节点；
- [ ] token/延迟按节点拆分；
- [ ] 不引入生产依赖；compose profile 默认不启动。

---

### M6 · vLLM vs HF 对比（P1，可选，2–3 天）

#### 4.6.1 目标

证明你理解推理服务的核心指标：TTFT、吞吐、p95、显存。

#### 4.6.2 方案

```text
experiments/vllm/
├── docker-compose.yml   # vllm/vllm-openai
├── bench.py             # OpenAI-compatible client，50 prompts，并发 1/4/8
├── baseline_hf.py       # transformers 逐条生成
└── README.md
```

模型：Qwen2.5-1.5B-Instruct（与 M7 一致，便于复用）。

输出表：

| 后端 | 并发 | TTFT (ms) | tokens/s | p95 (ms) | 显存 (GB) |
|---|---:|---:|---:|---:|---:|
| HF | 1 | … | … | … | … |
| vLLM | 1 | … | … | … | … |
| vLLM | 8 | … | … | … | … |

#### 4.6.3 验收标准

- [ ] 原始 JSON 保留，不只放汇总表；
- [ ] 说明测试硬件、模型版本、prompt 长度；
- [ ] 不接入主应用，不改变默认推理路径。

---

### M7 · LoRA SFT + DPO（P2，可选，6–8 天）

> **只在以下情况做**：你想投"训练/后训练"岗，或目标团队明确写 SFT/RLHF。纯应用开发岗优先级低于 M1–M4。

#### 4.7.1 数据

- 来源：`data/public-after-sales-v3` + `evaluation-agent-candidates-v2` 的 **train/validation**；
- **禁止使用 test split 训练**；
- 1,000 条指令数据：意图分类 400、带引用回答 400、无依据拒答 200；
- 900 train / 100 held-out（held-out 从 validation 取，不动 test）。

#### 4.7.2 实验

| 阶段 | 配置 | 评测 |
|---|---|---|
| Base | Qwen2.5-1.5B-Instruct | held-out 100 |
| SFT | QLoRA 4-bit，r=16，alpha=32，lr=2e-4，3 epoch | 同上 |
| DPO | 500 偏好对，β=0.1，1 epoch | 同上 + 100 条盲评 |

指标：意图准确率、格式合规率、拒答正确率、引用率、人工偏好胜率。

#### 4.7.3 交付物

```text
experiments/lora-sft/
├── README.md        # 一页实验报告
├── config.yaml
├── data/            # 生成脚本，不提交大文件
└── eval.py
docs/portfolio/lora-sft-report.md
```

#### 4.7.4 验收标准

- [ ] held-out 与训练集无重叠（用现有 leakage 工具检查）；
- [ ] loss 曲线、超参、显存、训练时长齐全；
- [ ] 明确写"合成数据、小样本、非生产模型"；
- [ ] 能解释 LoRA rank/alpha/lr/epoch 的选择。

---

### M8 · 作品集打包与演示（P0，2 天）

#### 4.8.1 文档

每项一页，统一结构：**问题 → 方案 → 指标 → 失败案例 → 局限**。

```text
docs/portfolio/
├── agent-benchmark.md
├── prompt-registry.md
├── mcp-server.md
├── retrieval-ann.md
├── observability.md
├── vllm-benchmark.md      # 可选
└── lora-sft-report.md     # 可选
```

#### 4.8.2 README 更新

在 README 增加一节"评测与实验"，放 3 个链接：Benchmark 报告、Prompt 版本表、MCP 演示。不要堆功能列表。

#### 4.8.3 演示

- 3 分钟录屏：登录 → 政策问答（引用）→ 退款草稿 → 审批 → 回执 → 查看 Benchmark 报告；
- 演示脚本写入 `docs/portfolio/demo-runbook.md`；
- 准备 A/C 两版简历（见审查文档第 8 节）。

#### 4.8.4 验收标准

- [ ] 面试官能在 5 分钟内从 README 找到任意一项证据；
- [ ] 所有数字都有分母和来源文件；
- [ ] 不出现"生产级""线上验证""多 Agent 效果更好"等无证据表述。

---

## 5. 新增 / 修改文件清单

### 5.1 新增

```text
prompts/                                  # M2
src/smart_cs/prompts/                     # M2
src/smart_cs/benchmark/                   # M1
src/smart_cs/mcp/                         # M3
data/agent-benchmark-v1/                  # M1
scripts/run_agent_benchmark.py            # M1
scripts/prompt_ab.py                      # M2
scripts/evaluate_ann.py                   # M4
scripts/demo_trace.py                     # M5
experiments/vllm/                         # M6
experiments/lora-sft/                     # M7
docs/portfolio/agent-benchmark.md         # M1/M8
docs/portfolio/prompt-registry.md         # M2/M8
docs/portfolio/mcp-server.md              # M3/M8
docs/portfolio/retrieval-ann.md           # M4
docs/portfolio/observability.md           # M5
tests/test_prompt_registry.py             # M2
tests/test_agent_benchmark.py             # M1
tests/test_mcp_server.py                  # M3
tests/test_benchmark_metrics.py           # M1
requirements-mcp.txt                      # M3
mcp.example.json                          # M3
docker-compose.observability.yml          # M5
```

### 5.2 修改（尽量小）

| 文件 | 改动 | 风险 |
|---|---|---|
| `src/smart_cs/agents/intent_router.py` | Prompt 改为 registry 读取，保留 fallback | 低，快照测试兜底 |
| `src/smart_cs/agents/knowledge_rag.py` | 同上（2 个 Prompt） | 低 |
| `src/smart_cs/agents/ticket_handler.py` | 同上 | 低 |
| `src/smart_cs/agents/compliance_checker.py` | 同上 | 低 |
| `src/smart_cs/agents/supervisor.py` | `AgentState` 增加 `prompt_versions` | 低 |
| `src/smart_cs/observability/context.py` | run 事件写入 prompt 版本 | 低 |
| `requirements.txt` | 显式加 `PyYAML`（已在 lock 中） | 低 |
| `README.md` | 增加"评测与实验"一节 | 无 |
| `docs/README.md` | 文档索引加新页面 | 无 |

**不修改**：默认检索策略、业务规则、审批流程、数据库 schema（M4 的实验索引除外，且在独立 schema）。

---

## 6. 测试与验收

### 6.1 测试分层

| 层级 | 内容 | 是否需外部服务 |
|---|---|---|
| 单元 | Prompt schema、指标计算、case 校验、MCP 参数校验 | 否 |
| 集成 | Benchmark fake 模式 8 条、MCP 工具调用（临时库） | 否（SQLite/临时 PG） |
| 端到端 | 现有 API/浏览器回归 | 是（PG/浏览器） |
| 实验 | Benchmark live、ANN、vLLM、SFT | 是（模型/GPU） |

### 6.2 必跑命令

```powershell
# 全量后端
.\.venv\Scripts\python.exe -m unittest discover -s tests -p "test_*.py"

# 新增模块
.\.venv\Scripts\python.exe -m unittest tests.test_prompt_registry tests.test_agent_benchmark tests.test_mcp_server tests.test_benchmark_metrics

# Benchmark 冒烟
.\.venv\Scripts\python.exe scripts/run_agent_benchmark.py --mode fake --limit 8

# 前端回归
cd frontend; npm run build; npm run test:e2e
```

### 6.3 全局验收

- [ ] 现有 422 项检查中，通过数不下降（跳过项不新增）；
- [ ] 默认启动路径不依赖 MCP/vLLM/Phoenix 等可选组件；
- [ ] 不提交任何 API Key、`.env`、`.local/` 报告；
- [ ] 新增文档中的所有数字可追溯到 JSON/命令；
- [ ] 每个模块一个独立 commit，消息写清"做了什么 + 验证命令"。

---

## 7. 排期

### 7.1 两周一档（只做核心）

| 天 | 任务 | 产出 |
|---|---|---|
| D1–D2 | M2 Prompt 注册表 + 快照测试 | `prompts/`、A/B 表 |
| D3–D5 | M1 case 设计 + runner + fake 模式 | 48 条 case、脚本 |
| D6–D7 | M1 三组 live 跑 + 报告 | benchmark 报告 |
| D8–D10 | M3 MCP Server + Inspector | 3 工具、截图 |
| D11–D12 | M8 文档 + 录屏 + 简历 | 作品集 |

### 7.2 四周一档（核心 + 增强）

| 周 | 任务 |
|---|---|
| W1 | M2 + M1 数据与 runner |
| W2 | M1 正式跑 + 报告；M3 MCP |
| W3 | M4 ANN 实验；M5 可观测性 |
| W4 | M8 打包；（可选）M6 vLLM |

### 7.3 可选加档

- M7 LoRA/DPO：+2 周（含数据构造、训练、评测、报告）；
- 仅在明确投训练岗时启动。

---

## 8. 需要你确认的 5 个决策

| # | 决策 | 选项 | 推荐 | 影响 |
|---|---|---|---|---|
| D1 | 本次范围 | A. 只做核心 M1/M2/M3/M8<br>B. 核心 + M4/M5<br>C. 全部含 M6/M7 | **B** | 决定 2 周还是 4 周 |
| D2 | Benchmark 运行模式 | A. 只做 live<br>B. fake 冒烟 + live 正式 | **B** | 无 Key 也能跑 CI；工作量 +1 天 |
| D3 | MCP 工具范围 | A. 3 个只读<br>B. 5 个含写工具 | **A** | 写工具会绕过审批，不建议 |
| D4 | 是否为 Benchmark 加前端页 | A. 不加，Markdown 报告<br>B. 加只读页 | **A** | 前端改动会拖慢进度 |
| D5 | 是否有 GPU 资源 | A. 有本地/云 GPU<br>B. 没有，跳过 M6/M7 | 按实际 | 决定 vLLM/LoRA 能否做 |

**确认方式**：回复例如"按 B 执行，D2 选 B，D3 选 A，有云 GPU"即可。未确认前不动代码。

### 8.1 已确认（2026-12-07）

| 决策 | 确认结果 |
|---|---|
| D1 范围 | **B：核心 + 增强**（M1–M5 + M8），约 4 周 |
| D2 Benchmark | **B：fake 冒烟 + live 正式** |
| D3 MCP 工具 | **A：3 个只读工具** |
| D4 前端页 | **A：不加，Markdown 报告** |
| D5 GPU | **暂无**；跳过 M6 vLLM 与 M7 LoRA/DPO |

**执行顺序**：M2 → M1 → M3 → M4 → M5 → M8。

### 8.2 实施进展（2026-12-07）

| 模块 | 状态 | 证据 |
|---|---|---|
| M2 Prompt 注册表 | ✅ 完成 | `prompts/`、`src/smart_cs/prompts/`、[prompt-registry.md](../portfolio/prompt-registry.md)、7 项测试 |
| M1 Agent Benchmark | ✅ 完成 | `data/agent-benchmark-v1/`（48 条）、`src/smart_cs/benchmark/`、[agent-benchmark.md](../portfolio/agent-benchmark.md)；3 次均值 current 92.4%、raw 74.3%、single 44.4% |
| M1b 端到端 Benchmark | ✅ 完成（2026-12-08 追加） | `data/agent-e2e-v1/`（14 条）、[agent-e2e-benchmark.md](../portfolio/agent-e2e-benchmark.md)；2 次均值 89.3%，workflow 81.3%、RAG 100%、未支持放行 0 |
| M3 标准 MCP Server | ✅ 完成 | `src/smart_cs/mcp/`、`requirements-mcp.txt`、[mcp-server.md](../portfolio/mcp-server.md)、7 项测试；Inspector 截图与 CLI 证据 |
| M4 检索实验 | ✅ 完成（负结果） | `scripts/evaluate_ann.py`、[retrieval-ann.md](../portfolio/retrieval-ann.md)；616 向量下 HNSW 无显著收益 |
| M5 可观测性 | ✅ 完成 | `docker-compose.observability.yml`、`scripts/demo_trace.py`、`scripts/demo_full_trace.py`、[observability.md](../portfolio/observability.md)；Phoenix 11 span trace 截图 |
| M8 作品集打包 | ✅ 完成 | README「评测与实验」、文档索引、简历条目、2:59 [演示视频](../portfolio/demo-aftercare.mp4)；主/Worker 镜像构建验证见 [部署说明](../deployment.md) |
| M8b 贡献矩阵 | ✅ 完成（2026-12-08 追加） | [contributions.md](../portfolio/contributions.md)、[contribution-evidence.md](contribution-evidence.md)、更新 project-qa 旧答案 |
| M6 vLLM | ⏭ 跳过 | 无 GPU |
| M7 LoRA/DPO | ⏭ 跳过 | 无 GPU；如后续有云 GPU 可按原方案补 |

---

## 9. 风险与回滚

| 风险 | 概率 | 影响 | 缓解 |
|---|---|---|---|
| Benchmark 结果不如预期 | 中 | 中 | 保留负结果；先跑小样本再扩 |
| Prompt 迁移改变行为 | 低 | 高 | 快照测试 + 逐字对比 |
| MCP SDK 不兼容 | 低 | 中 | 锁版本；只读工具先跑通 |
| 模型网关限流/费用 | 中 | 中 | fake 模式开发；live 分批次；记录成本 |
| 时间不够 | 高 | 中 | 严格按 P0 顺序；M4/M5 可后置 |
| 过度包装被面试官识破 | 中 | 高 | 所有结论带分母和局限；不写"生产级" |

**回滚策略**：

- 每个模块独立分支/commit，出问题直接 revert；
- Prompt 保留旧常量 fallback，环境变量可切回；
- MCP、ANN、vLLM、SFT 全部是独立进程/脚本，不影响主应用启动；
- 数据库实验使用独立 schema，跑完即删。

---

## 10. Definition of Done

一个模块算"完成"，必须同时满足：

1. **代码**：有类型、有错误处理、有测试；
2. **命令**：README 里有一条可复制执行的命令；
3. **数据**：原始结果 JSON 保留，报告数字可追溯；
4. **文档**：一页说明"问题/方案/指标/失败/局限"；
5. **叙事**：能用 30 秒向面试官解释"为什么做、怎么做、结果如何、下一步"；
6. **诚实**：不把候选标签写成人工金标，不把本地实验写成生产验证。

---

## 11. 确认后第一步

确认方案后，我建议按以下顺序开始：

1. 建分支 `feature/ai-internship-portfolio`；
2. 先做 **M2**（Prompt 注册表），因为它最小、可立即验证，也是 M1 的前置；
3. M2 合并后再做 M1，避免 Benchmark 结果绑定到未版本化的 Prompt。

---

*本文档是开发计划，不是完成报告；所有工作量按熟悉代码库后的估计，实际以开发中记录为准。*
