"""Synthetic demo orders and tickets for self-registered customer accounts.

Only enabled in local_demo mode (or explicitly) and only through the
registration transaction. Every row is owner-scoped and labelled as synthetic.
"""
from __future__ import annotations

import os
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from uuid import uuid4

from sqlalchemy import select

from smart_cs.db.models import Order, Ticket, TicketEvent, User, utcnow

SOURCE = 'registration_demo'
ORDER_STATUS_ORDER = ('pending_shipment', 'shipped', 'delivered', 'cancelled')


def demo_data_enabled():
    if os.getenv('DEMO_DATA_ON_REGISTER', '').strip().lower() in {'0', 'false', 'no', 'off'}:
        return False
    return os.getenv('APP_MODE', 'local_demo') == 'local_demo'


def _aware(value):
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)


async def provision_registration_demo(session, user_id, *, now=None):
    """Create a small, consistent demo portfolio for one customer inside the caller transaction."""
    existing = await session.scalar(select(Order.id).where(Order.user_id == user_id, Order.source == SOURCE).limit(1))
    if existing is not None:
        return {'orders': 0, 'tickets': 0, 'skipped': True}
    now = _aware(now or utcnow())
    tag = uuid4().hex[:8].upper()
    orders = [
        Order(
            id=f'DEMO-{tag}-01', user_id=user_id, product_name='降噪蓝牙耳机 Pro',
            paid_amount=Decimal('399.00'), currency='CNY', status='delivered',
            paid_at=now - timedelta(days=5), shipped_at=now - timedelta(days=4),
            delivered_at=now - timedelta(days=2), refunded_amount=Decimal('0.00'),
            refund_reserved_amount=Decimal('0.00'), return_policy='standard_7d',
            return_condition='intact', fact_version=1, source=SOURCE,
        ),
        Order(
            id=f'DEMO-{tag}-02', user_id=user_id, product_name='定制刻字机械键盘',
            paid_amount=Decimal('699.00'), currency='CNY', status='delivered',
            paid_at=now - timedelta(days=8), shipped_at=now - timedelta(days=7),
            delivered_at=now - timedelta(days=5), refunded_amount=Decimal('0.00'),
            refund_reserved_amount=Decimal('0.00'), return_policy='excluded',
            return_condition='intact', fact_version=1, source=SOURCE,
        ),
        Order(
            id=f'DEMO-{tag}-03', user_id=user_id, product_name='智能保温杯 500ml',
            paid_amount=Decimal('129.00'), currency='CNY', status='shipped',
            paid_at=now - timedelta(days=2), shipped_at=now - timedelta(days=1),
            delivered_at=None, refunded_amount=Decimal('0.00'),
            refund_reserved_amount=Decimal('0.00'), return_policy='standard_7d',
            return_condition='unknown', fact_version=1, source=SOURCE,
        ),
        Order(
            id=f'DEMO-{tag}-04', user_id=user_id, product_name='便携榨汁杯',
            paid_amount=Decimal('259.00'), currency='CNY', status='pending_shipment',
            paid_at=now - timedelta(hours=6), shipped_at=None, delivered_at=None,
            refunded_amount=Decimal('0.00'), refund_reserved_amount=Decimal('0.00'),
            return_policy='standard_7d', return_condition='unknown', fact_version=1, source=SOURCE,
        ),
        Order(
            id=f'DEMO-{tag}-05', user_id=user_id, product_name='便携蓝牙音箱',
            paid_amount=Decimal('199.00'), currency='CNY', status='delivered',
            paid_at=now - timedelta(days=42), shipped_at=now - timedelta(days=40),
            delivered_at=now - timedelta(days=38), refunded_amount=Decimal('0.00'),
            refund_reserved_amount=Decimal('0.00'), return_policy='standard_7d',
            return_condition='intact', fact_version=1, source=SOURCE,
        ),
        Order(
            id=f'DEMO-{tag}-06', user_id=user_id, product_name='折叠桌面支架',
            paid_amount=Decimal('89.00'), currency='CNY', status='cancelled',
            paid_at=now - timedelta(days=75), shipped_at=None, delivered_at=None,
            refunded_amount=Decimal('0.00'), refund_reserved_amount=Decimal('0.00'),
            return_policy='standard_7d', return_condition='unknown', fact_version=1, source=SOURCE,
        ),
    ]
    session.add_all(orders)
    await session.flush()

    staff_id = await session.scalar(
        select(User.id).where(User.role.in_(['support', 'admin'])).order_by(User.id).limit(1)
    )
    day = now.strftime('%Y%m%d')
    refund_ticket = f'TK-{day}-{tag}'
    consult_ticket = f'TK-{day}-{tag}T2'
    events = []
    if staff_id:
        refund_state = {'status': 'processing', 'version': 2, 'assignee_id': staff_id,
                        'updated_at': now - timedelta(hours=18)}
        consult_state = {'status': 'resolved', 'version': 3, 'assignee_id': staff_id,
                         'updated_at': now - timedelta(days=2)}
    else:
        refund_state = {'status': 'created', 'version': 1, 'assignee_id': None,
                        'updated_at': now - timedelta(hours=20)}
        consult_state = {'status': 'closed', 'version': 2, 'assignee_id': None,
                         'updated_at': now - timedelta(days=2)}

    refunds = Ticket(
        id=refund_ticket, user_id=user_id, order_id=orders[0].id, type='refund', priority='medium',
        status=refund_state['status'], summary='蓝牙耳机申请退货退款',
        details='演示数据：签收后希望退货退款，用于体验售后进度和资格核验。不对应真实交易。',
        requested_amount=Decimal('399.00'), source=SOURCE,
        created_at=now - timedelta(hours=20), updated_at=refund_state['updated_at'],
        version=refund_state['version'], assignee_id=refund_state['assignee_id'],
    )
    consult = Ticket(
        id=consult_ticket, user_id=user_id, order_id=orders[2].id, type='general', priority='low',
        status=consult_state['status'], summary='保温杯使用咨询',
        details='演示数据：咨询保温杯清洗和日常使用注意事项。不对应真实交易。',
        source=SOURCE, created_at=now - timedelta(days=3), updated_at=consult_state['updated_at'],
        version=consult_state['version'], assignee_id=consult_state['assignee_id'],
    )
    session.add_all([refunds, consult])
    await session.flush()

    events.append(TicketEvent(
        id=uuid4().hex, ticket_id=refunds.id, actor_id=user_id, actor_role='customer',
        event_type='created', from_status=None, to_status='created', ticket_version=1,
        source=SOURCE, note='演示数据：提交退货退款申请', created_at=now - timedelta(hours=20),
    ))
    if staff_id:
        events.append(TicketEvent(
            id=uuid4().hex, ticket_id=refunds.id, actor_id=staff_id, actor_role='support',
            event_type='status_changed', from_status='created', to_status='processing',
            ticket_version=2, source=SOURCE, note='演示数据：客服已受理，正在核实质检与退回信息',
            assignee_before=None, assignee_after=staff_id, created_at=now - timedelta(hours=18),
        ))

    events.append(TicketEvent(
        id=uuid4().hex, ticket_id=consult.id, actor_id=user_id, actor_role='customer',
        event_type='created', from_status=None, to_status='created', ticket_version=1,
        source=SOURCE, note='演示数据：提交使用咨询', created_at=now - timedelta(days=3),
    ))
    if staff_id:
        events.append(TicketEvent(
            id=uuid4().hex, ticket_id=consult.id, actor_id=staff_id, actor_role='support',
            event_type='status_changed', from_status='created', to_status='processing',
            ticket_version=2, source=SOURCE, note='演示数据：客服开始处理',
            assignee_before=None, assignee_after=staff_id, created_at=now - timedelta(days=2, hours=12),
        ))
        events.append(TicketEvent(
            id=uuid4().hex, ticket_id=consult.id, actor_id=staff_id, actor_role='support',
            event_type='status_changed', from_status='processing', to_status='resolved',
            ticket_version=3, source=SOURCE, note='演示数据：已说明清洗方式和使用注意事项',
            created_at=now - timedelta(days=2),
        ))
    else:
        events.append(TicketEvent(
            id=uuid4().hex, ticket_id=consult.id, actor_id=user_id, actor_role='customer',
            event_type='status_changed', from_status='created', to_status='closed',
            ticket_version=2, source=SOURCE, note='演示数据：用户确认问题已解决',
            created_at=now - timedelta(days=2),
        ))
    session.add_all(events)
    await session.flush()
    return {'orders': len(orders), 'tickets': 2, 'skipped': False}
