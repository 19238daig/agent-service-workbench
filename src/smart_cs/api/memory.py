"""Authenticated self-service memory settings and source inspection."""
from datetime import date
from typing import Literal

from fastapi import APIRouter, Depends, Query, Request, Response
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field
from sqlalchemy import select

from smart_cs.api.dependencies import current_identity
from smart_cs.db.models import MemoryEvent, MemoryProfileVersion
from smart_cs.memory.agent import FOLLOW_UP_SKILL
from smart_cs.memory.ledger import (
    POLICY_VERSION, change_profile, profile_at, rebuild_views, session_metadata, summaries,
)
from smart_cs.schemas.errors import ApplicationError

router = APIRouter(prefix='/api/memory', tags=['Agent 记忆'])


class ProfileEdit(BaseModel):
    model_config = ConfigDict(extra='forbid')
    field: Literal['reply_style', 'follow_up']
    value: Literal['concise', 'detailed', 'suggest', 'on_request'] | None
    valid_from: date
    expected_version: int = Field(ge=0)
    supersedes_version: int | None = Field(default=None, ge=1)
    request_id: str = Field(min_length=16, max_length=96, pattern=r'^[A-Za-z0-9_-]+$')


def database(request):
    db = getattr(request.app.state, 'database', None)
    if db is None:
        raise ApplicationError('MEMORY_UNAVAILABLE', '记忆存储暂时不可用。', 503)
    return db


def event_view(event):
    return {'event_id': event.id, 'kind': event.kind, 'field': event.fact_key,
            'source_ref': event.source_ref, 'supersedes_event_id': event.supersedes_event_id,
            'valid_from': event.valid_from, 'recorded_at': event.recorded_at, 'data': event.payload}


@router.get('/profile')
async def profile(request: Request, response: Response, valid_on: date | None = None,
                  known_at: AwareDatetime | None = None, actor=Depends(current_identity)):
    response.headers['Cache-Control'] = 'no-store'
    valid_on = valid_on or session_metadata('')['local_date']
    async with database(request).sessions() as session:
        fields = await profile_at(session, actor.subject_id, valid_on, known_at)
        versions = (await session.execute(select(MemoryProfileVersion.field, MemoryProfileVersion.version)
                    .where(MemoryProfileVersion.user_id == actor.subject_id)
                    .order_by(MemoryProfileVersion.version.desc()))).all()
    head = {}
    for field, version in versions:
        head.setdefault(field, version)
    return {'valid_on': valid_on, 'known_at': known_at, 'fields': fields, 'current_versions': head}


@router.put('/profile')
async def update_profile(body: ProfileEdit, request: Request, response: Response, actor=Depends(current_identity)):
    response.headers['Cache-Control'] = 'no-store'
    async with database(request).sessions.begin() as session:
        event = await change_profile(session, actor.subject_id, body.field, body.value, body.valid_from,
                                     'api:' + body.request_id, expected_version=body.expected_version,
                                     supersedes_version=body.supersedes_version)
        return event_view(event)


@router.get('/summaries')
async def list_summaries(request: Request, response: Response, topic: Literal['ticket', 'policy'] | None = None,
                         limit: int = Query(default=10, ge=1, le=30), actor=Depends(current_identity)):
    response.headers['Cache-Control'] = 'no-store'
    async with database(request).sessions() as session:
        return {'summaries': await summaries(session, actor.subject_id, topic=topic, limit=limit)}


@router.get('/events/{event_id}')
async def read_event(event_id: str, request: Request, response: Response, actor=Depends(current_identity)):
    response.headers['Cache-Control'] = 'no-store'
    async with database(request).sessions() as session:
        event = await session.scalar(select(MemoryEvent).where(
            MemoryEvent.id == event_id, MemoryEvent.user_id == actor.subject_id))
        if event is None:
            raise ApplicationError('MEMORY_EVENT_NOT_FOUND', '未找到记忆来源。', 404)
        return event_view(event)


@router.delete('/summaries/{event_id}')
async def forget_summary_route(event_id: str, request: Request, response: Response, actor=Depends(current_identity)):
    response.headers['Cache-Control'] = 'no-store'
    from smart_cs.memory.ledger import forget_summary
    async with database(request).sessions.begin() as session:
        return await forget_summary(session, actor.subject_id, event_id)


@router.post('/rebuild')
async def rebuild(request: Request, actor=Depends(current_identity)):
    async with database(request).sessions.begin() as session:
        return {'projected_events': await rebuild_views(session, actor.subject_id)}


@router.get('/skills')
async def skills(actor=Depends(current_identity)):
    return {'policy': POLICY_VERSION, 'skills': [FOLLOW_UP_SKILL]}
