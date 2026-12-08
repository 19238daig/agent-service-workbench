# Python 代码阅读顺序

1. 从根目录 `start.py` 进入 `src/smart_cs/cli.py`，了解环境读取、重复启动检查和浏览器入口。
2. 阅读 `settings.py`，理解根目录 `.env` 和数据路径定位。
3. 阅读 `api/main.py` 的生命周期和 `/api/chat`：模型未配置时返回提示，配置完成后建立 Graph。
4. 先阅读 `agents/intent_router.py` 的分类与实体提取，再阅读 `agents/supervisor.py` 中如何基于分类结果调度，以及 AgentState、条件边和回复合成。
5. 阅读 `knowledge_rag.py` 的 rewrite / retrieve / rerank / generate，以及 `ticket_handler.py` 的 create / query。
6. 阅读 `compliance_checker.py` 的规则和模型双阶段判断，以及 `json_output.py` 对格式化 JSON 的处理。
7. 阅读 `memory/`、`tools/`、`tracing/`，区分内存实现、外部连接和演示数据。
8. 最后阅读根目录 `tests/test_local.py`，理解无网络回归检查如何注入固定模型响应。

## 导入约定

项目内部导入统一使用 `smart_cs` 包名，例如：

```python
from smart_cs.agents.supervisor import create_supervisor_graph
from smart_cs.settings import PROJECT_ROOT, ENV_PATH
from smart_cs.tools.mcp_server import MCPToolServer
```

安装 `pip install --no-deps -e .` 后，任何工作目录都能导入源码包。
不在文件里手工修改 `sys.path`，不需要设置 `PYTHONPATH`。

## 配置和启动

本地配置只读取项目根目录 `.env`；可公开的空模板是 `.env.example`。
Windows 启动文件显式调用根目录 `.venv/Scripts/python.exe`，不会使用系统里的其他 Python。
相对向量索引路径通过 `project_path()` 定位到项目根目录。

## 回归检查关注点

- 知识回答经过合规检查后保留正确文本及会话历史。
- 退款工单保留 refund 类型，后续查询读取同一工单。
- 带格式标记的 JSON 不导致工单分类或合规结论被忽略。
- 无密钥状态下仍可查看文档，并能在首次保存配置后加载模型。
- 从不同工作目录启动时仍定位到同一份配置与数据目录。

四 Agent 协作会通过 `intent_details` 传递结构化分类，并在 `agent_steps` 记录当前轮的实际执行顺序。工单查询会使用已提取的 ticket_id；风险分支会生成真实答复再审查，避免空内容直接通过。
