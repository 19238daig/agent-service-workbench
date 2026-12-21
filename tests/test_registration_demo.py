"""Synthetic portfolio provisioning for registered demo customers."""
import os
import tempfile
from pathlib import Path
import unittest
from unittest.mock import patch

from sqlalchemy import func, select

from smart_cs.db.database import Database
from smart_cs.db.models import Order, Ticket, TicketEvent, User
from smart_cs.services.auth import AuthService
from smart_cs.services.demo_accounts import SOURCE, demo_data_enabled, provision_registration_demo


class RegistrationDemoTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        url = 'sqlite+aiosqlite:///' + str(Path(self.temp.name) / 'demo.db').replace('\\', '/')
        self.db = Database(url)
        await self.db.initialize(create_schema=True)
        async with self.db.sessions.begin() as session:
            session.add_all([
                User(id='old-customer', display_name='旧用户', role='customer', source='self_registered'),
                User(id='support-1', display_name='客服', role='support', source='auth_test'),
            ])

    async def asyncTearDown(self):
        await self.db.close()
        self.temp.cleanup()

    async def test_provision_creates_owned_orders_tickets_and_events_idempotently(self):
        async with self.db.sessions.begin() as session:
            session.add(User(id='new-customer', display_name='新用户', role='customer', source='self_registered'))
            await session.flush()
            first = await provision_registration_demo(session, 'new-customer')
            second = await provision_registration_demo(session, 'new-customer')
        self.assertEqual((first['orders'], first['tickets'], first['skipped']), (6, 2, False))
        self.assertTrue(second['skipped'])

        async with self.db.sessions() as session:
            orders = (await session.scalars(select(Order).where(Order.user_id == 'new-customer').order_by(Order.id))).all()
            tickets = (await session.scalars(select(Ticket).where(Ticket.user_id == 'new-customer').order_by(Ticket.id))).all()
            events = (await session.scalars(select(TicketEvent).where(TicketEvent.ticket_id.in_([t.id for t in tickets])))).all()
        self.assertEqual(len(orders), 6)
        self.assertTrue(all(row.source == SOURCE for row in orders))
        self.assertEqual({row.status for row in orders}, {'pending_shipment', 'shipped', 'delivered', 'cancelled'})
        self.assertEqual(len(tickets), 2)
        self.assertTrue(all(row.source == SOURCE for row in tickets))
        self.assertEqual(len(events), 5)
        self.assertEqual({(event.ticket_id, event.ticket_version) for event in events}, {
            (tickets[0].id, 1), (tickets[0].id, 2),
            (tickets[1].id, 1), (tickets[1].id, 2), (tickets[1].id, 3),
        })
        linked = next(ticket for ticket in tickets if ticket.order_id)
        self.assertIn(linked.order_id, [order.id for order in orders])

    async def test_registration_provisions_in_local_demo_and_respects_disable_flag(self):
        env = {'AUTH_REGISTRATION_ENABLED': 'true', 'AUTH_MIN_PASSWORD_LENGTH': '6', 'APP_MODE': 'local_demo'}
        with patch.dict(os.environ, env, clear=False):
            service = AuthService(self.db)
            first = await service.register('demo-new-1', '123456', '演示新用户', '127.0.0.1')
            self.assertEqual(first.source, 'self_registered')
            experience = await service.register('demo-a1b2c3d4', '123456', '体验用户', '127.0.0.1')
            self.assertEqual(experience.source, 'demo_experience')
            async with self.db.sessions() as session:
                self.assertEqual(await session.scalar(select(func.count()).select_from(Order).where(Order.user_id == first.id)), 6)
                self.assertEqual(await session.scalar(select(func.count()).select_from(Ticket).where(Ticket.user_id == first.id)), 2)
        with patch.dict(os.environ, {**env, 'DEMO_DATA_ON_REGISTER': 'false'}, clear=False):
            second = await AuthService(self.db).register('demo-new-2', '123456', '无演示数据用户', '127.0.0.1')
            async with self.db.sessions() as session:
                self.assertEqual(await session.scalar(select(func.count()).select_from(Order).where(Order.user_id == second.id)), 0)

    def test_demo_provisioning_is_limited_to_local_demo_mode(self):
        with patch.dict(os.environ, {'APP_MODE': 'pilot'}, clear=False):
            os.environ.pop('DEMO_DATA_ON_REGISTER', None)
            self.assertFalse(demo_data_enabled())
        with patch.dict(os.environ, {'APP_MODE': 'local_demo', 'DEMO_DATA_ON_REGISTER': 'false'}, clear=False):
            self.assertFalse(demo_data_enabled())
        with patch.dict(os.environ, {'APP_MODE': 'local_demo'}, clear=False):
            os.environ.pop('DEMO_DATA_ON_REGISTER', None)
            self.assertTrue(demo_data_enabled())


if __name__ == '__main__':
    unittest.main()
