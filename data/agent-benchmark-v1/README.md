# agent-benchmark-v1

48 条**决策层** Agent 评测任务，冻结于 2026-12-07。不是人工金标，不用于宣称生产准确率。

## 内容

| 文件 | 说明 |
|---|---|
| `cases.jsonl` | 48 条任务，一行一个 `BenchmarkCase` |
| `manifest.json` | 条数、分类计数、SHA-256、fixture 编号、未测量项 |
| `README.md` | 本文件 |

分类计数：policy_single 8、policy_multi 6、order_query 7、ticket_query 5、refund_action 7、missing_slot 5、compliance_block 6、multi_turn 4。

## 生成

不要直接改 `cases.jsonl`。修改 `scripts/build_agent_benchmark.py` 后重新生成：

```powershell
.\.venv\Scripts\python.exe scripts/build_agent_benchmark.py
.\.venv\Scripts\python.exe scripts/build_agent_benchmark.py --check
```

## 运行

```powershell
# 冒烟
.\.venv\Scripts\python.exe scripts/run_agent_benchmark.py --mode fake --config current --limit 8

# 正式
.\.venv\Scripts\python.exe scripts/run_agent_benchmark.py --mode live --config current
```

结果写入 `.local/benchmark/`，汇总见 [docs/portfolio/agent-benchmark.md](../../docs/portfolio/agent-benchmark.md)。

## 口径

- 度量路由、工具、参数、缺槽追问、越权拦截和最终状态；
- 不评分自由文本质量，不执行审批后的真实写入；
- 固定 SQLite fixture，不使用真实客户数据；
- 48 条为人工编写/改写的候选任务，`human_gold=false`。