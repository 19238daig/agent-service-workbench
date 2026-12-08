# Prompt 注册表与版本化

> 目的：把散落在 Agent 代码里的 Prompt 变成**有身份、有版本、可对比、可回滚**的配置。
> 对应 JD 关键词：Prompt Engineering、可复现实验、工程规范。

## 1. 改了什么

迁移前：6 个 Prompt 以 Python 字符串常量写在 5 个 Agent 文件里，无法知道一次运行用的是哪版指令，也无法安全地做 A/B。

迁移后：

```text
prompts/
├── intent_router/system/v1.yaml
├── knowledge_rag/system/v1.yaml
├── knowledge_rag/query_rewrite/v1.yaml
├── ticket_handler/system/v1.yaml
├── compliance_checker/system/v1.yaml
└── action_planner/system/v1.yaml
```

每个文件包含：

| 字段 | 作用 |
|---|---|
| `role` / `name` / `version` | 唯一身份，必须与目录路径一致 |
| `system` | 实际发送给模型的指令文本 |
| `description` / `changelog` | 变更原因，便于 Code Review |
| `variables` | 模板变量声明（如 `query`） |
| `few_shot` | 可选示例，参与哈希 |

注册表代码在 `src/smart_cs/prompts/`：

- `spec.py`：Pydantic 校验，未知字段直接拒绝；
- `registry.py`：加载、缓存、版本选择、哈希；
- `__init__.py`：对外 API。

## 2. 版本选择规则

优先级从高到低：

1. 显式参数：`get_prompt_text("intent_router", "system", "v2")`
2. `PROMPT_VERSION_INTENT_ROUTER_SYSTEM` 环境变量
3. `PROMPT_VERSION_INTENT_ROUTER` 环境变量
4. 默认 `v1`

**默认固定为 `v1` 而不是"最新版"**，这样新增实验版本不会悄悄改变主流程行为。切换版本必须显式配置。

## 3. 运行记录

一次聊天运行会在持久化记录和响应中带上：

```json
{
  "intent_router.system": {"version": "v1", "sha256": "c957..."},
  "knowledge_rag.system": {"version": "v1", "sha256": "c336..."},
  "ticket_handler.system": {"version": "v1", "sha256": "629a..."},
  "compliance_checker.system": {"version": "v1", "sha256": "1462..."},
  "action_planner.system": {"version": "v1", "sha256": "1f1b..."},
  "knowledge_rag.query_rewrite": {"version": "v1", "sha256": "6863..."}
}
```

含义：同一个 run 可以回答"这轮用的是哪版 Prompt、内容有没有变"。

## 4. 如何做 A/B

```powershell
# 冒烟：不调用真实模型
.\.venv\Scripts\python.exe scripts/prompt_ab.py --versions v1 --fake --limit 8

# 正式：需要 .env 中配置模型网关
.\.venv\Scripts\python.exe scripts/prompt_ab.py --versions v1,v2 --limit 300
```

输出：

- 控制台 Markdown 表；
- `.local/prompt-ab/<timestamp>.json`：逐样本结果；
- `.local/prompt-ab/<timestamp>.md`：可粘贴到报告的汇总表。

指标：路由准确率（含错误）、单路由宏 F1、路由/任务/实体联合正确率、格式错误数、p95 延迟。

### 4.1 一次真实 A/B（2026-12-07，前 30 条 test）

`v2` 相对 `v1` 只加了一条规则："缺少订单/工单编号时不得编造，由服务器追问"。

| 版本 | 样本 | 路由准确率 | 宏 F1 | 联合正确率 | 格式错误 | p95 延迟 (ms) |
|---|---:|---:|---:|---:|---:|---:|
| v1 | 30 | 93.33% | 89.90% | 83.33% | 0 | 9737.5 |
| v2 | 30 | 93.33% | 89.90% | **86.67%** | 0 | 11597.6 |

结论：联合正确率从 83.33% 升到 86.67%（+1 条），路由和 F1 不变；样本只有 30 条，只能算方向性信号，不能宣称显著提升。证据见 [prompt-ab-summary.json](prompt-ab-summary.json)。

> 评测集是 `data/evaluation-agent-candidates-v2/intent/test.jsonl`，标签为**候选标注**（`pending_human_review`），不是人工金标。A/B 结果只用于版本间方向性比较，不宣称真实业务准确率。

## 5. 验证

```powershell
.\.venv\Scripts\python.exe -m unittest tests.test_prompt_registry -v
```

测试覆盖：

- 6 个 v1 Prompt 的 SHA-256 字节稳定（迁移前后行为不变）；
- 版本优先级与缺失版本的错误信息；
- Agent 模块确实读取注册表，而不是继续使用内联字符串；
- 自定义 Prompt 根目录 + 多版本发现。

## 6. 边界

- 本次迁移的是 4 个 Agent 和动作计划组件的 6 个 Prompt；`retrieval/grounding.py` 与 `services/compliance.py` 中的审查 Prompt 尚未迁移，避免一次改动过大。
- A/B 脚本目前只覆盖意图路由；RAG 生成的质量对比继续使用现有 v2 评测流程。
- Prompt 版本化本身不提升效果，它解决的是**可归因**：效果变化能定位到具体版本，而不是"感觉改了以后好一点"。

## 7. 面试一句话

> 我把 Prompt 当成代码资产管理：每个 Prompt 有 role/name/version 和内容哈希，运行时记录实际版本，A/B 用冻结测试集并保留分母。默认版本锁定 v1，实验版本必须显式切换，避免"改了 Prompt 但不知道线上用的是哪版"。
