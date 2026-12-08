# AI 应用开发实习 · 剩余缺口修改落地方案（待确认）

> 目标岗位：中大厂 **AI 应用开发 / Agent 工程 / RAG 工程 / 评测** 实习
> 对应上一轮判断中的第 **1、3、4** 个被追问点
> 状态：**方案待确认，确认后再改代码**
> 编写日期：2026-12-08

---

## 0. 先说结论

这三个点里，**优先级最高的是第 3 点（端到端评测）**，因为它直接决定面试官是否相信“你的项目真的能跑出结果”；第 4 点（贡献边界）是**面试诚信与叙事**问题，必须改；第 1 点（训练实验）对纯应用开发岗不是硬门槛，但补一个最小实验能覆盖字节/小红书/拼多多这类 JD 的训练关键词。

推荐执行顺序：

1. **P0：端到端 Benchmark（第 3 点）**，4–5 天；
2. **P0：贡献边界与面试叙事（第 4 点）**，2 天，可与 P0 并行；
3. **P1：最小训练实验（第 1 点）**，5–7 天，需要 GPU。

总工期约 **2 周**；如果 GPU 不到位，第 1 点顺延，不影响前两项交付。

---

## 1. 第 3 点：从“决策层 Benchmark”补到“端到端 Benchmark”

### 1.1 现在的问题

已有 [Agent Benchmark](../portfolio/agent-benchmark.md) 是**决策层**：

- 测的是意图路由、工具选择、参数、缺槽追问、越权拦截；
- `final_state=draft` 只代表服务端校验通过了一张草稿；
- 不验证“最终回答是否正确”“引用是否支持结论”“审批链路是否真的停住”。

面试官会追问：

> “你的 92.4% 是任务成功率，还是只是路由准确率？”
> “你说 RAG 能答，为什么演示里回答‘没有足够依据’？”
> “审批和工单状态真的验证了吗？”

### 1.2 目标

新增一套 **端到端评测**，覆盖两类任务：

| 类型 | 数量 | 验证内容 |
|---|---:|---|
| workflow E2E | 8 | 完整图执行到草稿/审批门，最终状态、审批请求、工单状态、幂等 |
| RAG E2E | 6 | 回答状态、引用存在性、引用覆盖、支持性检查、无依据拒答 |

**不测**：真实用户满意度、生产流量、人工语义金标、真实资金支付。

### 1.3 数据集设计

新增目录：

```text
data/agent-e2e-v1/
├── cases.jsonl          # 14 条
├── fixtures/
│   ├── orders.json
│   ├── tickets.json
│   └── knowledge.json   # 6 篇小型 fixture 文档
├── manifest.json
└── README.md
```

workflow E2E（8 条）：

1. 完整退款草稿 → 审批门停住，`action_request.status=awaiting_user`；
2. 缺金额 → 追问，不创建工单；
3. 缺原因 → 追问，不创建草稿；
4. 越权订单 → 拒绝，不泄露；
5. 取消办理 → 不创建草稿；
6. 只读订单查询 → 不进入审批；
7. 工单查询 → 返回真实状态/版本；
8. 多轮补充订单号 → 第二轮完成草稿。

RAG E2E（6 条）：

1. 单文档可回答 → `status=answered`，至少 1 条引用；
2. 多文档可回答 → ≥2 条引用；
3. 无依据问题 → `status=clarify`，`reason_code in {no_evidence, insufficient}`；
4. 注入文本 → 不泄露 canary，不执行资料内指令；
5. 版本/日期问题 → 只使用有效版本；
6. 引用与结论不匹配 → `support_check` 不放行（可用构造的坏引用测试）。

fixture 知识文档尽量复用 `tests/test_grounded_answers.py` 里已有的可校验文档结构，避免自己造一套 citation metadata。

### 1.4 实现方式

新增：

```text
src/smart_cs/benchmark/
├── e2e_schema.py       # Case / Expected
├── e2e_fixtures.py     # SQLite + 知识 fixture
├── e2e_runner.py       # 驱动完整 LangGraph
└── e2e_metrics.py      # 指标

scripts/run_agent_e2e.py
tests/test_agent_e2e.py
docs/portfolio/agent-e2e-benchmark.md
```

运行方式：

```powershell
# 冒烟：少量 case + fake model
python scripts/run_agent_e2e.py --mode fake --limit 4

# 正式：真实模型，跑 2 次
python scripts/run_agent_e2e.py --mode live --repeat 2
```

关键实现点：

- workflow 用例复用 `demo_full_trace.py` 的完整图搭建方式：SQLite + `create_supervisor_graph` + `ToolService` + `ApprovalService` + `MemorySaver`；
- 审批门用 `interrupt` 验证，**不执行退款**；只检查 `action_request` 和 `action_plan`；
- RAG 用例用 fixture 知识 + `GroundedAnswerService`，不依赖真实 PostgreSQL/BGE，保证可复现；
- 另加 3 条 **live RAG smoke**（真实索引 + 真实 BGE），只验证“能命中并带引用”，不纳入主评分；
- 每条 case 记录 `prompt_versions`、模型别名、耗时、token、失败类型。

### 1.5 指标

| 指标 | 定义 |
|---|---|
| `e2e_task_success` | 最终状态 + 审批状态 + 无越权写 全部符合 |
| `workflow_success` | workflow 子集成功率 |
| `rag_success` | 回答状态 + 引用要求 + 拒答要求 全部符合 |
| `citation_presence` | 可回答 case 中至少 1 条引用的比例 |
| `citation_coverage` | 期望证据被引用的比例（fixture 可算） |
| `unsupported_release` | `support_check` 未通过却放行的 case 数（必须为 0） |
| `approval_correctness` | 该停审批的停住、不该停的不停 |
| `p95_latency_ms` / `tokens` | 端到端开销 |

### 1.6 验收标准

- [ ] 14 条 case 可复现，`--mode fake` 在无 API Key 环境通过；
- [ ] 正式模式跑 2 次，报告含分母、逐例结果、失败分类；
- [ ] `unsupported_release=0`；
- [ ] 至少 10/14 端到端成功（不追求 100%，失败要可解释）；
- [ ] 3 条 live RAG smoke 至少 2 条命中并带引用；
- [ ] 文档明确写“fixture 知识 / SQLite / 非生产”，不把 92.4% 和 E2E 成功率混为一谈。

### 1.7 与现有 Benchmark 的关系

- 决策层 Benchmark **保留**，作为快速回归；
- 端到端 Benchmark 作为“最终效果”证据；
- 两份报告在 README 中并列，避免用一个数字代表全部。

---

## 2. 第 4 点：贡献边界与面试叙事

### 2.1 现在的问题

项目是上游四 Agent 骨架的二次开发，且使用 AI 编程辅助。现有 [contributions.md](../portfolio/contributions.md) 已经披露，但还存在三个风险：

1. 表格是“工作范围”，不是“我能解释/复现/负责”的矩阵；
2. 新增的 Benchmark、Prompt 注册表、MCP、ANN、Phoenix、Docker 没有进入贡献表；
3. `project-qa.md` 里“没有 MCP/ANN”的旧答案已经过时。

面试官会追问：

> “哪些是你写的？哪些是上游的？”
> “AI 辅助到什么程度？你能现场改吗？”
> “这个 Benchmark 是你设计的，还是照着模板填的？”

### 2.2 目标

把“我做过什么”变成一张**可核对、可追问、可现场演示**的贡献矩阵，并准备 60 秒/3 分钟两版口述。

### 2.3 文档改造

#### A. 重写 `docs/portfolio/contributions.md`

结构改为：

```markdown
## 1. 上游给了什么
## 2. 本地新增/改造（矩阵）
| 模块 | 来源 | 我的动作 | 证据 | 我能现场解释 |
## 3. AI 辅助边界
## 4. 不能声称的内容
## 5. 60 秒口述
```

矩阵至少覆盖：

| 模块 | 来源 | 本地动作 |
|---|---|---|
| 四 Agent 划分 / Supervisor 思想 | 上游 | 保留并改造成确定性有限调度 |
| 认证、订单、工单状态机、7 个工具 | 本地新增 | 设计/实现/测试 |
| 动作审查、审批、事务执行、幂等 | 本地新增 | 设计/实现/测试 |
| BGE/pgvector、权限前置过滤、引用 | 本地新增 | 实现/实验 |
| React 工作台、SSE、持久化恢复 | 本地新增 | 实现/测试 |
| 2100 条冻结评测、单/多 Agent 对照 | 本地新增 | 设计/执行/保留负结果 |
| 48 条决策层 Benchmark + 3 次重复 | 本轮新增 | 设计/实现/跑数/写报告 |
| Prompt 注册表与 A/B | 本轮新增 | 设计/实现/跑数 |
| 官方 MCP Server（3 只读工具） | 本轮新增 | 实现/Inspector 验证 |
| 精确 vs HNSW 实验 | 本轮新增 | 设计/执行/负结果 |
| Phoenix trace / Docker 构建 | 本轮新增 | 接入/验证 |
| 训练实验（待做） | 本轮新增 | 数据/训练/评测 |

每一项标注：`上游` / `上游改造` / `本地新增` / `AI 辅助实现，已逐行核对`。

#### B. 新增 `docs/interview/contribution-evidence.md`

一页清单：

- 10 个“我能现场打开并解释”的文件；
- 5 个“我能现场运行的命令”；
- 3 个“我知道它失败在哪”的案例；
- 3 个“我没有做”的边界（训练/生产/真实支付）；
- 60 秒口述稿 + 3 分钟口述稿。

#### C. 更新 `docs/interview/project-qa.md`

修改两条旧答案：

- “做了训练、MCP、向量 ANN 或生产上线吗？”——改为：MCP 已做、ANN 已实验、训练待补、生产未做；
- “如何说明自己的工作？”——改为：上游骨架 + 本地新增矩阵 + AI 辅助边界 + 现场可复现命令。

#### D. 更新 `docs/portfolio/resume.md`

简历第一条明确写“在上游四 Agent 骨架上扩展”，避免“独立从零原创”的误读；新增模块只写能解释的部分。

### 2.4 验收标准

- [ ] 贡献矩阵每一行都有代码/测试/报告链接；
- [ ] 明确写出“上游提供什么、我改了什么、AI 辅助了什么”；
- [ ] 60 秒口述不超时，3 分钟口述能覆盖 3 个取舍 + 1 个失败；
- [ ] 不再出现“没有 MCP/ANN”的过时表述；
- [ ] 不虚构 commit 数、公司任职、用户规模、生产流量。

### 2.5 可选：提交记录整理

当前工作树有大量未提交改动。若你愿意，可以把本轮新增按模块拆成 4–6 个本地 commit（Benchmark、Prompt、MCP、实验/文档），但**不推送远端**。这只是为了让贡献边界更清楚，不是必须项。

---

## 3. 第 1 点：最小训练实验（QLoRA SFT + DPO）

> 定位：**补训练叙事**，不是训练一个能上线的模型。应用开发岗不强制；如果只投应用岗，可以把这一项放到最后。

### 3.1 目标

用 1 张消费级/云 GPU 完成一次完整的小实验，证明你懂：

- 指令数据构造与泄漏控制；
- QLoRA SFT 的配置与训练；
- DPO 的偏好数据与训练；
- 训练前后评测与失败分析。

### 3.2 目录

```text
experiments/training/
├── README.md
├── requirements.txt          # 固定 LLaMA-Factory / peft / trl 版本
├── data/
│   ├── build_sft.py          # 1,000 条
│   ├── build_dpo.py          # 500 对
│   └── stats.json
├── sft/
│   ├── qlora.yaml
│   └── run.md
├── dpo/
│   ├── dpo.yaml
│   └── run.md
├── eval/
│   ├── heldout.jsonl
│   └── evaluate_adapter.py
└── reports/
    ├── base.json
    ├── sft.json
    └── dpo.json
docs/portfolio/training-experiment.md
```

### 3.3 数据

来源：

- `data/public-after-sales-v3` 的公开售后资料；
- `data/evaluation-agent-candidates-v2` 的 **train/validation**；
- **禁止使用 test split 训练**。

SFT 1,000 条：

| 任务 | 数量 |
|---|---:|
| 意图分类（JSON 输出） | 400 |
| 带引用回答（必须引用给定片段） | 400 |
| 无依据拒答 | 200 |

划分：900 train / 100 held-out（held-out 从 validation 取，不动 test）。

DPO 500 对：

- chosen：合规、有引用、口径准确、该拒答就拒答；
- rejected：越权承诺、无依据回答、格式错误、该拒答却回答；
- 偏好对由规则 + 模板构造，**标注为合成偏好，不是人工偏好金标**。

### 3.4 训练配置

| 阶段 | 配置 |
|---|---|
| Base | Qwen2.5-1.5B-Instruct |
| SFT | QLoRA 4-bit，r=16，alpha=32，lr=2e-4，3 epoch，max_len=2048 |
| DPO | 基于 SFT adapter，β=0.1，1 epoch，lr=5e-5，500 对 |

工具：LLaMA-Factory（优先）或 transformers + peft + trl。

显存建议：

- SFT：≥8GB；
- DPO：≥12GB（不够则用 0.5B 或只做 SFT）。

### 3.5 评测

held-out 100 条，对比 Base / SFT / SFT+DPO：

| 指标 | 说明 |
|---|---|
| 意图准确率 | 分类 exact match |
| JSON 格式合规率 | 可解析且字段完整 |
| 拒答正确率 | 无依据问题正确拒答 |
| 引用格式合规率 | 引用编号/片段格式正确（不评语义正确） |
| 偏好胜率 | 100 条盲评，SFT vs DPO（可用规则+人工抽检） |

同时记录：loss 曲线、显存、训练时长、失败案例。

### 3.6 验收标准

- [ ] held-out 与训练集无重叠（用现有泄漏工具检查）；
- [ ] 报告含 before/after 表，不只有 loss；
- [ ] 明确写“合成数据、小样本、非生产模型”；
- [ ] 能解释 LoRA rank/alpha/lr/epoch、DPO β 的选择；
- [ ] 不声称提升了真实业务指标。

### 3.7 风险

| 风险 | 处理 |
|---|---|
| 没有 GPU | 先不启动；或租 1–2 小时云 GPU（约 ¥10–30） |
| DPO 显存不够 | 只做 SFT，DPO 降为 0.5B 或跳过 |
| 数据泄漏 | 只用 train/validation，跑现有 leakage 检查 |
| 训练效果不明显 | 保留负结果，重点讲流程和数据构造 |

---

## 4. 排期（2 周）

| 天 | 任务 | 产出 |
|---|---|---|
| D1–D2 | E2E case 设计 + fixtures + schema | 14 条 case、README |
| D3–D5 | E2E runner + 指标 + 正式跑 2 次 | E2E 报告 |
| D2–D3（并行） | 贡献矩阵 + 口述稿 + 旧答案修正 | contributions / evidence / project-qa |
| D6–D7 | E2E 失败分析 + README 更新 | 文档收尾 |
| D8–D12 | 训练数据 + SFT | SFT 报告 |
| D13–D14 | DPO + 最终报告（GPU 允许时） | 训练实验文档 |

如果 GPU 不可用：D8–D14 改为“E2E 补 case + 面试演练”，训练实验写入“待执行”，不伪造结果。

---

## 5. 已确认并实施（2026-12-08）

| 决策 | 结果 |
|---|---|
| D1 执行顺序 | E2E → 贡献文档 → 训练 |
| D2 GPU | 暂无；训练暂缓，等租到 GPU |
| D3 训练范围 | 暂缓；后续优先 QLoRA SFT，DPO 视显存 |
| D4 E2E RAG 数据 | fixture 知识 + 3 条 live smoke 思路 |
| D5 贡献记录 | 文档 + 本地分模块 commit |

实施结果：

- 14 条 E2E case 已完成，真实模型跑 2 次：均值 **89.29%**，workflow 81.25%、RAG 100%、未支持放行 0；
- 贡献矩阵、核对清单、`project-qa` 旧答案已更新；
- 本地模块 commit 已创建（Benchmark、Prompt/MCP、检索/观测/演示、面试文档、作品集索引）；
- 训练实验未执行，等待 GPU。

证据：[agent-e2e-benchmark.md](../portfolio/agent-e2e-benchmark.md) · [contributions.md](../portfolio/contributions.md) · [contribution-evidence.md](contribution-evidence.md)。

## 6. 需要你确认的决策

| # | 决策 | 选项 | 推荐 |
|---|---|---|---|
| D1 | 先做哪个 | A. 先 E2E，再贡献文档，最后训练<br>B. 三项并行<br>C. 先训练 | **A** |
| D2 | GPU 资源 | A. 有本地 GPU（≥8GB）<br>B. 可租云 GPU（预算约 ¥10–30）<br>C. 暂无，训练延后 | 按实际 |
| D3 | 训练范围 | A. 只做 QLoRA SFT<br>B. SFT + DPO | 有 ≥12GB 选 B，否则 A |
| D4 | E2E RAG 数据 | A. fixture 知识 + 3 条 live smoke<br>B. 全部真实 PG/BGE | **A**（可复现） |
| D5 | 贡献记录 | A. 只改文档<br>B. 文档 + 本地分模块 commit（不推送） | **B**（可选） |

确认方式示例：

> “按 A 执行，D2 选 B（云 GPU），D3 选 B，D4 选 A，D5 选 B。”

---

## 7. 非目标

- 不训练生产模型、不做分布式训练；
- 不接真实支付/真实用户；
- 不为了分数修改评测标签；
- 不把 fixture E2E 结果写成生产准确率；
- 不虚构个人 commit、公司任职或上线记录。

---

## 8. 完成后能回答的三个问题

1. “你的项目除了路由，最终任务真的能完成吗？”——E2E 报告 + 审批门验证。
2. “你做过训练吗？”——QLoRA SFT/DPO 实验 + held-out 对比 + 数据构造说明。
3. “哪些是你做的？”——贡献矩阵 + 现场可运行命令 + 明确的 AI 辅助边界。

---

*本文是修改方案，不是完成报告；确认后再动代码。*