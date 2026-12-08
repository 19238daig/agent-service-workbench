"""Read-only MCP tool handlers.

The MCP surface deliberately exposes no write tool: refunds and ticket
transitions still require the existing plan → review → confirmation →
approval → execution path.
"""
from __future__ import annotations

import os
from typing import Any, Awaitable, Callable

from smart_cs.db.database import configured_database
from smart_cs.repositories.orders import OrderRepository
from smart_cs.repositories.tickets import PostgresTicketRepository
from smart_cs.schemas.errors import ApplicationError
from smart_cs.schemas.identity import IdentityContext
from smart_cs.services.orders import OrderService
from smart_cs.services.tickets import TicketService

Search = Callable[[str, int], Awaitable[list[dict]]]


class ToolHandlers:
    def __init__(self, *, identity: IdentityContext | None = None, database=None, search: Search | None = None):
        self.identity = identity or self._identity_from_env()
        self.database = database
        self._search = search

    @staticmethod
    def _identity_from_env() -> IdentityContext:
        subject = os.getenv("MCP_PRINCIPAL_ID", "").strip()
        if not subject:
            raise ValueError("MCP_PRINCIPAL_ID is required; the server refuses to start without an explicit demo principal")
        role = os.getenv("MCP_PRINCIPAL_ROLE", "customer").strip() or "customer"
        if role not in {"customer", "support", "admin"}:
            raise ValueError("MCP_PRINCIPAL_ROLE must be customer, support or admin")
        return IdentityContext(subject_id=subject, authenticated=True, mode="authenticated_session", role=role)

    async def _database(self):
        if self.database is not None:
            return self.database, False
        database = configured_database()
        if database is None:
            raise ApplicationError("DATABASE_NOT_CONFIGURED", "MCP server needs DATABASE_URL.", 503)
        return database, True

    async def search_knowledge(self, query: str, top_k: int = 5) -> dict:
        query = query.strip()
        if not query:
            raise ApplicationError("INVALID_RETRIEVAL_QUERY", "query must not be empty.", 422)
        if not 1 <= top_k <= 10:
            raise ApplicationError("INVALID_TOP_K", "top_k must be between 1 and 10.", 422)
        if self._search is not None:
            documents = await self._search(query, top_k)
        else:
            database, owned = await self._database()
            try:
                from smart_cs.memory.bge_memory import BGEKnowledgeMemory
                documents = await BGEKnowledgeMemory(database).search(query, top_k)
            finally:
                if owned:
                    await database.close()
        return {"query": query, "results": [
            {"content": doc.get("content", ""), "source": doc.get("source", ""),
             "score": doc.get("score"), "metadata": doc.get("metadata", {})}
            for doc in documents
        ]}

    async def get_order(self, order_id: str) -> dict:
        database, owned = await self._database()
        try:
            facts = await OrderService(OrderRepository(database)).get(self.identity, order_id)
            return {"order": facts.model_dump(mode="json")}
        finally:
            if owned:
                await database.close()

    async def get_ticket(self, ticket_id: str) -> dict:
        database, owned = await self._database()
        try:
            ticket = await TicketService(PostgresTicketRepository(database)).get(self.identity, ticket_id)
            return {"ticket": ticket.model_dump(mode="json")}
        finally:
            if owned:
                await database.close()

    async def dispatch(self, name: str, arguments: dict[str, Any]) -> dict:
        allowed = {
            "search_knowledge": self.search_knowledge,
            "get_order": self.get_order,
            "get_ticket": self.get_ticket,
        }
        handler = allowed.get(name)
        if handler is None:
            raise ApplicationError("TOOL_NOT_FOUND", f"Unknown tool: {name}", 404)
        try:
            return await handler(**arguments)
        except TypeError as error:
            raise ApplicationError("INVALID_TOOL_ARGUMENTS", f"Invalid arguments for {name}.", 422) from error