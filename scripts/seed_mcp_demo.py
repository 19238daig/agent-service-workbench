"""Create a throwaway SQLite database for the MCP Inspector demo.

Usage:
    python scripts/seed_mcp_demo.py
    MCP_PRINCIPAL_ID=demo-customer DATABASE_URL=sqlite+aiosqlite:///... python -m smart_cs.mcp
"""
from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path

from smart_cs.db.database import Database
from smart_cs.db.models import Order, Ticket, User
from smart_cs.settings import PROJECT_ROOT

DB_PATH = PROJECT_ROOT / ".local" / "mcp-demo" / "demo.db"


async def main() -> int:
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    if DB_PATH.exists():
        DB_PATH.unlink()
    database = Database("sqlite+aiosqlite:///" + DB_PATH.as_posix())
    now = datetime(2026, 12, 7, 12, tzinfo=timezone.utc)
    try:
        await database.initialize(create_schema=True)
        async with database.sessions.begin() as session:
            session.add(User(id="demo-customer", display_name="MCP Demo Customer", role="customer"))
            await session.flush()
            session.add(Order(
                id="ORDER-A-1001", user_id="demo-customer", product_name="Demo Product",
                paid_amount=Decimal("500.00"), currency="CNY", status="pending_shipment",
                paid_at=now - timedelta(days=1), refunded_amount=Decimal("100.01"),
                refund_reserved_amount=Decimal("49.99"), return_policy="standard_7d",
                return_condition="intact", fact_version=3,
            ))
            await session.flush()
            session.add(Ticket(
                id="TICKET-A-1001", user_id="demo-customer", order_id="ORDER-A-1001",
                type="refund", priority="medium", status="processing",
                summary="MCP demo ticket", details="MCP demo ticket details", version=2,
            ))
        print(f"seeded {DB_PATH}")
        print(f"DATABASE_URL=sqlite+aiosqlite:///{DB_PATH.as_posix()}")
    finally:
        await database.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))