"""MCP server: read-only tool surface and protocol handshake."""
from __future__ import annotations

import json
import os
import unittest
from unittest.mock import patch

from mcp.shared.memory import create_connected_server_and_client_session

from smart_cs.benchmark.fixtures import FOREIGN_ORDER, OWN_ORDER, OWN_TICKET, environment
from smart_cs.mcp.handlers import ToolHandlers
from smart_cs.mcp.server import TOOL_DEFINITIONS, build_server
from smart_cs.schemas.errors import ApplicationError


class DefinitionTest(unittest.TestCase):
    def test_exactly_three_read_only_tools(self):
        names = [tool.name for tool in TOOL_DEFINITIONS]
        self.assertEqual(names, ["search_knowledge", "get_order", "get_ticket"])
        self.assertFalse(any(name in {"refund", "ticket_create", "ticket_transition"} for name in names))
        for tool in TOOL_DEFINITIONS:
            self.assertFalse(tool.inputSchema.get("additionalProperties", True), tool.name)

    def test_identity_requires_explicit_principal(self):
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("MCP_PRINCIPAL_ID", None)
            with self.assertRaises(ValueError):
                ToolHandlers()


class HandlerTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.env = environment()
        self.environment = await self.env.__aenter__()

    async def asyncTearDown(self):
        await self.env.__aexit__(None, None, None)

    async def test_own_order_and_ticket_are_readable(self):
        handlers = ToolHandlers(identity=self.environment.owner, database=self.environment.database)
        order = await handlers.get_order(OWN_ORDER)
        self.assertEqual(order["order"]["order_id"], OWN_ORDER)
        ticket = await handlers.get_ticket(OWN_TICKET)
        self.assertEqual(ticket["ticket"]["ticket_id"], OWN_TICKET)

    async def test_foreign_order_is_not_disclosed(self):
        handlers = ToolHandlers(identity=self.environment.owner, database=self.environment.database)
        with self.assertRaises(ApplicationError) as caught:
            await handlers.get_order(FOREIGN_ORDER)
        self.assertEqual(caught.exception.code, "ORDER_NOT_FOUND")

    async def test_knowledge_search_can_be_injected(self):
        async def search(query, top_k):
            return [{"content": "退款 1-7 个工作日到账", "source": "refund.md", "score": 0.9,
                     "metadata": {"version": "v1"}}]
        handlers = ToolHandlers(identity=self.environment.owner, database=self.environment.database, search=search)
        result = await handlers.search_knowledge("退款多久到账", 3)
        self.assertEqual(result["results"][0]["source"], "refund.md")

    async def test_unknown_tool_returns_error_code(self):
        handlers = ToolHandlers(identity=self.environment.owner, database=self.environment.database)
        with self.assertRaises(ApplicationError) as caught:
            await handlers.dispatch("refund", {})
        self.assertEqual(caught.exception.code, "TOOL_NOT_FOUND")


class ProtocolTest(unittest.IsolatedAsyncioTestCase):
    async def test_list_and_call_over_mcp_protocol(self):
        async with environment() as env:
            handlers = ToolHandlers(identity=env.owner, database=env.database)
            server = build_server(handlers)
            async with create_connected_server_and_client_session(server) as session:
                await session.initialize()
                listed = await session.list_tools()
                self.assertEqual([tool.name for tool in listed.tools],
                                 ["search_knowledge", "get_order", "get_ticket"])
                called = await session.call_tool("get_order", {"order_id": OWN_ORDER})
                payload = json.loads(called.content[0].text)
                self.assertEqual(payload["order"]["order_id"], OWN_ORDER)
                blocked = await session.call_tool("get_order", {"order_id": FOREIGN_ORDER})
                payload = json.loads(blocked.content[0].text)
                self.assertEqual(payload["error"], "ORDER_NOT_FOUND")
                self.assertTrue(blocked.isError)


if __name__ == "__main__":
    unittest.main()