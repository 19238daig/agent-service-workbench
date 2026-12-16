"""Administrator-only LLM Wiki topic/revision endpoints."""
from fastapi import APIRouter, Depends, Query, Request

from smart_cs.api.dependencies import administrator
from smart_cs.schemas.errors import ApplicationError
from smart_cs.schemas.wiki import (
    WikiManualRevisionRequest, WikiPublishRequest, WikiTopicCreate, WikiWithdrawRequest,
)
from smart_cs.services.wiki_admin import WikiAdminService

router = APIRouter(prefix='/api/admin/wiki', tags=['主题页'])


def service(request: Request):
    db = getattr(request.app.state, 'database', None)
    if db is None:
        raise ApplicationError('DATABASE_REQUIRED', '主题页管理需要数据库。', 503)
    return WikiAdminService(db)


@router.post('/topics', status_code=201)
async def create_topic(body: WikiTopicCreate, request: Request, identity=Depends(administrator)):
    return await service(request).create_topic(identity, body)


@router.get('/topics')
async def list_topics(request: Request, limit: int = Query(20, ge=1, le=100), offset: int = Query(0, ge=0),
                      status: str | None = Query(default=None, max_length=24),
                      domain: str | None = Query(default=None, max_length=60),
                      identity=Depends(administrator)):
    return await service(request).list_topics(identity, status=status, domain=domain, limit=limit, offset=offset)


@router.get('/revisions/{revision_id}')
async def revision_detail(revision_id: str, request: Request, identity=Depends(administrator)):
    return await service(request).revision_detail(identity, revision_id)


@router.post('/topics/{topic_id}/revisions', status_code=201)
async def manual_revision(topic_id: str, body: WikiManualRevisionRequest, request: Request,
                          identity=Depends(administrator)):
    return await service(request).create_manual_revision(identity, topic_id, body)


@router.post('/revisions/{revision_id}/publish')
async def publish(revision_id: str, body: WikiPublishRequest, request: Request,
                  identity=Depends(administrator)):
    return await service(request).publish(identity, revision_id, body)


@router.post('/topics/{topic_id}/withdraw')
async def withdraw(topic_id: str, body: WikiWithdrawRequest, request: Request,
                   identity=Depends(administrator)):
    return await service(request).withdraw(identity, topic_id, body)
