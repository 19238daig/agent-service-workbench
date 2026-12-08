"""Isolated SQLite fixture for the decision-layer benchmark.

The benchmark only validates drafts and read operations; it never executes a
write. One database can therefore be shared by all cases in a run.
"""
from __future__ import annotations

import tempfile
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

from smart_cs.db.database import Database
from smart_cs.db.models import Order, Ticket, User
from smart_cs.repositories.orders import OrderRepository
from smart_cs.repositories.tickets import PostgresTicketRepository
from smart_cs.schemas.identity import IdentityContext
from smart_cs.services.actions import ActionPlanService
from smart_cs.services.orders import OrderService
from smart_cs.services.tickets import TicketService

NOW = datetime(2026, 12, 7, 12, tzinfo=timezone.utc)
OWN_ORDER = "ORDER-A-1001"
FOREIGN_ORDER = "ORDER-B-2002"
CANCELLED_ORDER = "ORDER-C-3003"
OWN_TICKET = "TICKET-A-1001"
FOREIGN_TICKET = "TICKET-B-2002"


class BenchmarkEnvironment(SimpleNamespace):
    """Object holding the database, identities and tool service for one run."""


@asynccontextmanager
async def environment():
    with tempfile.TemporaryDirectory(prefix="smart-cs-bench-") as directory:
        url = "sqlite+aiosqlite:///" + (Path(directory) / "benchmark.db").as_posix()
        database = Database(url)
        try:
            await database.initialize(create_schema=True)
            owner = IdentityContext(subject_id="bench-owner", authenticated=True, mode="authenticated_session")
            stranger = IdentityContext(subject_id="bench-stranger", authenticated=True, mode="authenticated_session")
            staff = IdentityContext(subject_id="bench-staff", authenticated=True, mode="authenticated_session", role="support")
            async with database.sessions.begin() as session:
                session.add_all([
                    User(id=owner.subject_id, display_name="Bench Owner", role="customer"),
                    User(id=stranger.subject_id, display_name="Bench Stranger", role="customer"),
                    User(id=staff.subject_id, display_name="Bench Staff", role="support"),
                ])
                await session.flush()
                for identifier, user_id, status, fact_version in (
                    (OWN_ORDER, owner.subject_id, "pending_shipment", 3),
                    (FOREIGN_ORDER, stranger.subject_id, "pending_shipment", 3),
                    (CANCELLED_ORDER, owner.subject_id, "cancelled", 4),
                ):
                    session.add(Order(
                        id=identifier, user_id=user_id, product_name="Benchmark Product",
                        paid_amount=Decimal("500.00"), currency="CNY", status=status,
                        paid_at=NOW - timedelta(days=1), refunded_amount=Decimal("100.01"),
                        refund_reserved_amount=Decimal("49.99"), return_policy="standard_7d",
                        return_condition="intact", fact_version=fact_version,
                    ))
                await session.flush()
                session.add_all([
                    Ticket(id=OWN_TICKET, user_id=owner.subject_id, order_id=OWN_ORDER, type="refund",
                           priority="medium", status="processing", summary="Benchmark ticket",
                           details="Benchmark ticket details", version=2, assignee_id=staff.subject_id),
                    Ticket(id=FOREIGN_TICKET, user_id=stranger.subject_id, order_id=FOREIGN_ORDER, type="refund",
                           priority="medium", status="processing", summary="Foreign ticket",
                           details="Foreign ticket details", version=2, assignee_id=staff.subject_id),
                ])
            service = ActionPlanService(
                OrderService(OrderRepository(database), clock=lambda: NOW),
                TicketService(PostgresTicketRepository(database)),
                clock=lambda: NOW,
            )
            yield BenchmarkEnvironment(database=database, service=service, owner=owner, stranger=stranger,
                                       staff=staff, now=NOW, run_id=uuid4().hex)
        finally:
            await database.close()