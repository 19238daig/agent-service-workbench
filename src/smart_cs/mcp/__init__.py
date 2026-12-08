"""Local read-only MCP server built on the official Python SDK."""
from smart_cs.mcp.handlers import ToolHandlers
from smart_cs.mcp.server import TOOL_DEFINITIONS, build_server

__all__ = ["TOOL_DEFINITIONS", "ToolHandlers", "build_server"]