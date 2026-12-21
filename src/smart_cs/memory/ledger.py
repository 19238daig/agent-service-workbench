"""Owner-scoped append-only events and synchronous memory projections."""
from datetime import date, datetime, timedelta, timezone
from uuid import uuid4
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
import os
import re

from sqlalchemy import delete, exists, select
from sqlalchemy.orm import aliased

from smart_cs.db.models import MemoryEvent, MemoryProfileVersion, MemorySummary, User, utcnow
from smart_cs.schemas.errors import ApplicationError

POLICY_VERSION = 'agent-memory-v1'
PROFILE_VALUES = {'reply_style': frozenset({'concise', 'detailed'}), 'follow_up': frozenset({'suggest', 'on_request'})}
STYLE_NAMES = {'concise': '简短', 'detailed': '详细'}
STYLE_COMMAND = re.compile(r'请?(?:记住|更正)[：:\s]*(?:从\s*(\d{4}-\d{2}-\d{2})\s*起[，,\s]*)?(?:以后)?(?:回复风格为|回复请)?(简短|详细)[。！!\s]*')
FOLLOW_COMMAND = re.compile(r'请?(?:记住|更正)[：:\s]*(主动提醒我跟进工单|只在我询问时提醒跟进工单)[。！!\s]*')
TICKET_ID = re.compile(r'TK-\d{8}-[0-9A-F]{6}')


def session_metadata(session_id, now=None):
    """Computed on demand. Never add these fields to the ledger or graph state."""
    now = now or utcnow()
    try:
        zone = ZoneInfo(os.getenv('MEMORY_TIMEZONE', 'Asia/Shanghai'))
    except ZoneInfoNotFoundError:
        zone = timezone(timedelta(hours=8))
    return {'session_id': session_id, 'local_date': now.astimezone(zone).date()}


def profile_command(text):
    text = text.strip()
    follow = FOLLOW_COMMAND.fullmatch(text)
    if follow:
        return 'follow_up', 'suggest' if follow.group(1).startswith('主动') else 'on_request', None
    match = STYLE_COMMAND.fullmatch(text)
    if match is None:
        return None
    start, label = match.groups()
    try:
        valid_from = date.fromisoformat(start) if start else None
    except ValueError:
        return 'invalid_date'
    return 'reply_style', 'concise' if label == '简短' else 'detailed', valid_from


async def lock_owner(session, user_id):
    if await session.scalar(select(User.id).where(User.id == user_id).with_for_update()) is None:
        raise ApplicationError('MEMORY_OWNER_NOT_FOUND', '未找到此账号。', 404)


async def event_by_key(session, user_id, event_key):
    return await session.scalar(select(MemoryEvent).where(
        MemoryEvent.user_id == user_id, MemoryEvent.event_key == event_key))


async def add_event(session, user_id, event_key, kind, source_ref, payload, **fields):
    event = MemoryEvent(id=uuid4().hex, user_id=user_id, event_key=event_key, kind=kind,
                        source_ref=source_ref, payload=payload, **fields)
    session.add(event)
    await session.flush()
    return event


def project(session, event):
    data = event.payload
    if event.kind == 'profile_change':
        session.add(MemoryProfileVersion(
            event_id=event.id, user_id=event.user_id, field=event.fact_key, version=data['version'],
            value=data['value'], valid_from=event.valid_from, recorded_at=event.recorded_at))
    elif event.kind == 'turn_result' and data.get('topic'):
        session.add(MemorySummary(
            event_id=event.id, user_id=event.user_id, session_id=data['session_id'], topic=data['topic'],
            status=data['status'], ticket_id=data.get('ticket_id'), summary_text=data.get('summary_text'),
            recorded_at=event.recorded_at))


async def change_profile(session, user_id, field, value, valid_from, request_key, *,
                         source_ref='profile_settings', expected_version=None, supersedes_version=None):
    if field not in PROFILE_VALUES or (value is not None and value not in PROFILE_VALUES[field]):
        raise ApplicationError('INVALID_MEMORY_FIELD', '请选择支持的记忆字段和值。', 422)
    await lock_owner(session, user_id)
    prior = await event_by_key(session, user_id, request_key)
    if prior is not None:
        if (prior.fact_key, prior.payload['value'], prior.valid_from, prior.payload.get('corrects')) != (
                field, value, valid_from, supersedes_version):
            raise ApplicationError('MEMORY_IDEMPOTENCY_CONFLICT', '同一请求标识的记忆内容已存在。', 409)
        return prior
    versions = select(MemoryProfileVersion).where(
        MemoryProfileVersion.user_id == user_id, MemoryProfileVersion.field == field)
    head = await session.scalar(versions.order_by(MemoryProfileVersion.version.desc()).limit(1))
    version = head.version if head else 0
    if expected_version is not None and expected_version != version:
        raise ApplicationError('MEMORY_VERSION_CONFLICT', '记忆已更新，请刷新后再提交。', 409)
    replaced = None
    if supersedes_version is not None:
        replaced = await session.scalar(versions.where(MemoryProfileVersion.version == supersedes_version))
        if replaced is None or await session.scalar(select(MemoryEvent.id).where(
                MemoryEvent.user_id == user_id, MemoryEvent.supersedes_event_id == replaced.event_id).limit(1)):
            raise ApplicationError('MEMORY_VERSION_CONFLICT', '更正目标已被替代或不存在。', 409)
    event = await add_event(session, user_id, request_key, 'profile_change', source_ref,
                            {'version': version + 1, 'value': value, 'corrects': supersedes_version},
                            fact_key=field, valid_from=valid_from,
                            supersedes_event_id=replaced.event_id if replaced else None)
    project(session, event)
    return event


async def profile_at(session, user_id, valid_on, known_at=None, field=None):
    correction = aliased(MemoryEvent)
    known_at = known_at or utcnow()
    query = select(MemoryProfileVersion, MemoryEvent.source_ref).join(
        MemoryEvent, MemoryEvent.id == MemoryProfileVersion.event_id).where(
        MemoryProfileVersion.user_id == user_id, MemoryProfileVersion.recorded_at <= known_at,
        ~exists(select(correction.id).where(
            correction.user_id == user_id, correction.supersedes_event_id == MemoryProfileVersion.event_id,
            correction.recorded_at <= known_at)))
    if field is not None:
        query = query.where(MemoryProfileVersion.field == field)
    result = {}
    next_start = {}
    for row, source in (await session.execute(query.order_by(
            MemoryProfileVersion.field, MemoryProfileVersion.valid_from.desc(), MemoryProfileVersion.version.desc()))).all():
        if row.valid_from > valid_on:
            next_start[row.field] = row.valid_from
        elif row.field not in result:
            result[row.field] = {'value': row.value, 'version': row.version, 'event_id': row.event_id,
                                 'source_ref': source, 'valid_from': row.valid_from.isoformat(),
                                 'valid_to': next_start[row.field].isoformat() if row.field in next_start else None,
                                 'recorded_at': row.recorded_at.isoformat()}
    return result


async def summaries(session, user_id, *, topic=None, other_than=None, session_id=None, limit=3, with_ticket=False):
    query = select(MemorySummary, MemoryEvent.source_ref).join(
        MemoryEvent, MemoryEvent.id == MemorySummary.event_id).where(
        MemorySummary.user_id == user_id, MemorySummary.recorded_at >= utcnow()-timedelta(days=30))
    if topic:
        query = query.where(MemorySummary.topic == topic)
    if with_ticket:
        query = query.where(MemorySummary.ticket_id.is_not(None))
    if other_than:
        query = query.where(MemorySummary.session_id != other_than)
    if session_id:
        query = query.where(MemorySummary.session_id == session_id)
    rows = (await session.execute(query.order_by(
        MemorySummary.recorded_at.desc(), MemorySummary.event_id.desc()).limit(limit))).all()
    return [{'event_id': row.event_id, 'source_ref': source, 'session_id': row.session_id,
             'topic': row.topic, 'status': row.status, 'ticket_id': row.ticket_id,
             'summary_text': row.summary_text,
             'recorded_at': row.recorded_at.isoformat()} for row, source in rows]


async def record_input(session, prepared, text):
    user_id, message_id = prepared.identity.subject_id, prepared.user_message_id
    await lock_owner(session, user_id)
    await add_event(session, user_id, f'message:{message_id}', 'user_message', message_id,
                    {'session_id': prepared.session_id, 'turn_id': prepared.turn_id})
    candidate = profile_command(text)
    if isinstance(candidate, tuple):
        field, value, valid_from = candidate
        await change_profile(session, user_id, field, value,
                             valid_from or session_metadata(prepared.session_id)['local_date'],
                             f'profile:{message_id}', source_ref=message_id)


async def record_result(session, prepared, status, response, source_ref):
    user_id = prepared.identity.subject_id
    await lock_owner(session, user_id)
    key = f'run:{prepared.run_id}'
    if await event_by_key(session, user_id, key) is not None:
        return
    payload = {'session_id': prepared.session_id, 'turn_id': prepared.turn_id, 'status': status}
    if response is not None and response.compliance_passed:
        plan = response.action_plan
        execution = response.action_execution
        ticket_id = execution.get('ticket_id') or plan.get('parameters', {}).get('ticket_id')
        if response.memory_trace:
            payload['memory_trace'] = response.memory_trace
            ticket_id = response.memory_trace.get('ticket_id') or ticket_id
        if execution or plan.get('tool', '').startswith('ticket_') or response.intent == 'ticket_handler' or ticket_id:
            payload['topic'] = 'ticket'
            if isinstance(ticket_id, str) and TICKET_ID.fullmatch(ticket_id):
                payload['ticket_id'] = ticket_id
        elif response.knowledge_result.get('status') == 'answered':
            payload['topic'] = 'policy'
        if payload.get('topic'):
            # Deterministic, privacy-minimized summary text. Never copy raw user
            # questions or model answers into the long-lived memory ledger.
            topic_label = '政策咨询' if payload['topic'] == 'policy' else '服务工单'
            ticket_text = f"，关联工单 {payload['ticket_id']}" if payload.get('ticket_id') else ''
            payload['summary_text'] = f"{topic_label}相关记录，处理状态：{payload['status']}{ticket_text}。"[:600]
    event = await add_event(session, user_id, key, 'turn_result', source_ref, payload)
    project(session, event)


async def forget_summary(session, user_id, event_id):
    await lock_owner(session, user_id)
    row = await session.scalar(select(MemorySummary).where(
        MemorySummary.event_id == event_id, MemorySummary.user_id == user_id))
    if row is None:
        raise ApplicationError('MEMORY_SUMMARY_NOT_FOUND', '当前账号未找到此记忆摘要。', 404)
    await session.delete(row)
    await session.flush()
    return {'forgotten': event_id}


async def rebuild_views(session, user_id):
    await lock_owner(session, user_id)
    await session.execute(delete(MemorySummary).where(MemorySummary.user_id == user_id))
    await session.execute(delete(MemoryProfileVersion).where(MemoryProfileVersion.user_id == user_id))
    events = (await session.scalars(select(MemoryEvent).where(
        MemoryEvent.user_id == user_id, MemoryEvent.kind.in_(['profile_change', 'turn_result'])))).all()
    for event in events:
        project(session, event)
    await session.flush()
    return len(events)
