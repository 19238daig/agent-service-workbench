# 标准 MCP Server：3 个只读工具

> 目的：用**官方 MCP Python SDK** 暴露售后工具，证明理解 `tools/list`、`tools/call` 和 stdio transport，而不是只写一个"像 MCP"的 JSON-RPC 类。
> 对应 JD 关键词：MCP、工具调用、Agent 工具/技能体系。

## 1. 做了什么

新增独立包 `src/smart_cs/mcp/`：

| 文件 | 作用 |
|---|---|
| `handlers.py` | 3 个只读工具的实现，复用现有业务服务与权限 |
| `server.py` | 官方 SDK `Server` + `stdio_server`，注册工具 schema |
| `__main__.py` | `python -m smart_cs.mcp` 入口 |
| `requirements-mcp.txt` | 可选依赖 `mcp>=1.2,<2` |
| `mcp.example.json` | MCP Client 配置示例 |

工具：

| 工具 | 参数 | 返回 | 权限 |
|---|---|---|---|
| `search_knowledge` | `query`, `top_k` (1–10) | 片段 + 来源 + 版本元数据 | 按 principal 过滤公开知识 |
| `get_order` | `order_id` | 订单事实 | 仅本人订单 |
| `get_ticket` | `ticket_id` | 工单状态/版本/允许的流转 | 仅本人或受理客服 |

**有意不暴露写工具。** 退款、转人工、状态变更仍走 Web 端的"计划 → 审查 → 用户确认 → 审批 → 事务执行"链路。MCP 只做只读查询，避免绕过审批。

## 2. 与原来的 `tools/mcp_server.py` 的区别

| 维度 | 原实现 `src/smart_cs/tools/mcp_server.py` | 新实现 `src/smart_cs/mcp/` |
|---|---|---|
| 协议 | 自研 JSON-RPC 2.0 方法名 `tools/list`、`tools/call` | 官方 MCP SDK |
| Transport | 无标准 transport，仅进程内调用 | stdio（`stdio_server`） |
| Client 兼容 | 自定义客户端 | Claude Desktop / MCP Inspector / 任意标准 Client |
| 工具 | 4 个 mock 工具（含写工具 `ticket_create`） | 3 个真实只读工具 |
| 定位 | 内部实验，保留不动 | 可对外演示的标准 Server |

原实现保留，文档中标注为"内部工具协议实验"，不再称为标准 MCP。

## 3. 运行

```powershell
# 1. 安装可选依赖
.\.venv\Scripts\python.exe -m pip install -r requirements-mcp.txt

# 2. 指定 demo principal（必须是数据库里真实存在的账号 subject_id）
$env:MCP_PRINCIPAL_ID="demo-customer"
$env:MCP_PRINCIPAL_ROLE="customer"

# 3. stdio 启动
.\.venv\Scripts\python.exe -m smart_cs.mcp
```

MCP Inspector：

```powershell
npx @modelcontextprotocol/inspector .venv/Scripts/python.exe -m smart_cs.mcp
```

Client 配置（`mcp.example.json`）：

```json
{
  "mcpServers": {
    "smart-cs": {
      "command": "python",
      "args": ["-m", "smart_cs.mcp"],
      "env": {
        "MCP_PRINCIPAL_ID": "demo-customer",
        "MCP_PRINCIPAL_ROLE": "customer"
      }
    }
  }
}
```

## 4. 验证

```powershell
.\.venv\Scripts\python.exe -m unittest tests.test_mcp_server -v
```

### 4.1 Inspector 手动验证（2026-12-07）

- Inspector v2.13.0，官方 SDK `mcp 1.30.0`；
- 用独立 SQLite demo 库启动 stdio server，Inspector 显示 **Connected**；
- `tools/list` 返回 3 个工具；
- `get_order(ORDER-A-1001)` 返回本人订单；
- `get_order(ORDER-B-2002)` 返回 `ORDER_NOT_FOUND`，且 `isError=true`。

证据：[Inspector 截图](mcp-inspector.png) · [CLI 原始输出](mcp-inspector-cli.txt)。

测试覆盖：

- 工具列表恰好 3 个，且没有任何写工具；
- 本人订单/工单可读，他人订单返回 `ORDER_NOT_FOUND` 且不泄露内容；
- 未设置 `MCP_PRINCIPAL_ID` 时服务拒绝启动；
- 通过官方 SDK 的内存 transport 完成 `initialize → tools/list → tools/call` 握手；
- 越权调用返回结构化错误码，而不是堆栈或空结果。

## 5. 边界

- 本地演示，不是生产 MCP 服务；
- `search_knowledge` 依赖真实 PostgreSQL/pgvector 索引；没有索引时返回明确错误；
- principal 由环境变量指定，不做 OAuth/多租户；
- 只读，不包含审批与写入，因此不能用来演示"通过 MCP 退款"。

## 6. 面试一句话

> 我用官方 MCP SDK 把订单、工单、知识检索包成 3 个只读工具，走 stdio transport，用 Inspector 和内存 transport 两套方式验证了 `tools/list`/`tools/call`。写操作故意不暴露，因为退款必须经过 Web 端的审批和事务执行，不能让 MCP 成为绕过审批的旁路。
