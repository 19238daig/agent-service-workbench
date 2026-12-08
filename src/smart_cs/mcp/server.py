"""Official MCP SDK server (stdio transport).

Run:
    MCP_PRINCIPAL_ID=demo-customer python -m smart_cs.mcp

This is a local, read-only demo surface. It is not a production MCP service and
does not expose write tools.
"""
from __future__ import annotations

import json
import sys

from mcp.server import Server
from mcp.server.stdio import stdio_server
from mcp.types import CallToolResult, TextContent, Tool

from smart_cs.mcp.handlers import ToolHandlers
from smart_cs.schemas.errors import ApplicationError

TOOL_DEFINITIONS = [
    Tool(
        name="search_knowledge",
        description="Search the published after-sales knowledge base. Returns snippets with source and version metadata.",
        inputSchema={
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Search query", "minLength": 1},
                "top_k": {"type": "integer", "description": "Number of snippets (1-10)", "minimum": 1, "maximum": 10, "default": 5},
            },
            "required": ["query"],
            "additionalProperties": False,
        },
    ),
    Tool(
        name="get_order",
        description="Read one order owned by the configured principal. No writes.",
        inputSchema={
            "type": "object",
            "properties": {"order_id": {"type": "string", "description": "Order identifier"}},
            "required": ["order_id"],
            "additionalProperties": False,
        },
    ),
    Tool(
        name="get_ticket",
        description="Read one ticket visible to the configured principal. No writes.",
        inputSchema={
            "type": "object",
            "properties": {"ticket_id": {"type": "string", "description": "Ticket identifier"}},
            "required": ["ticket_id"],
            "additionalProperties": False,
        },
    ),
]


def build_server(handlers: ToolHandlers | None = None, name: str = "smart-cs-mcp") -> Server:
    handlers = handlers or ToolHandlers()
    server = Server(name, version="1.0.0", instructions=(
        "Read-only after-sales tools. Refunds and ticket status changes require the "
        "web approval flow and are intentionally not exposed here."
    ))

    @server.list_tools()
    async def list_tools() -> list[Tool]:
        return TOOL_DEFINITIONS

    @server.call_tool()
    async def call_tool(tool_name: str, arguments: dict):
        try:
            result = await handlers.dispatch(tool_name, arguments or {})
        except ApplicationError as error:
            result = {"error": error.code, "message": error.message}
            return CallToolResult(content=[TextContent(type="text", text=json.dumps(result, ensure_ascii=False))], isError=True)
        except Exception:
            result = {"error": "TOOL_FAILED", "message": "Tool execution failed."}
            return CallToolResult(content=[TextContent(type="text", text=json.dumps(result, ensure_ascii=False))], isError=True)
        return [TextContent(type="text", text=json.dumps(result, ensure_ascii=False))]

    return server


async def serve() -> None:
    server = build_server()
    async with stdio_server() as (read_stream, write_stream):
        await server.run(read_stream, write_stream, server.create_initialization_options())


def main() -> int:
    try:
        import anyio
        anyio.run(serve)
    except ValueError as error:
        print(f"smart-cs-mcp: {error}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())