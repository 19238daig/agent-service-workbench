"""Owner-scoped answer feedback and administrator review list."""
from uuid import uuid4

from fastapi import APIRouter, Depends, Query, Request, Response
from sqlalchemy import func, select

from smart_cs.api.dependencies import administrator, current_identity
from smart_cs.db.models import AnswerFeedback, ChatMessage, ExecutionRun, User, utcnow
from smart_cs.schemas.errors import ApplicationError
from smart_cs.schemas.feedback import FeedbackSubmission

router = APIRouter(tags=['回答反馈'])

REASON_LABELS = {
    'irrelevant_citation': '引用不相关',
    'outdated_policy': '政策过期',
    'not_resolved': '没有解决问题',
    'misunderstood': '理解错问题',
    'unsafe': '不安全',
    'other': '其他',
}


def database(request: Request):
    db = getattr(request.app.state, 'database', None)
    if db is None:
        raise ApplicationError('DATABASE_REQUIRED', '回答反馈暂时不可用，请稍后重试。', 503)
    return db


def view(row: AnswerFeedback, display_name: str | None = None):
    data = {
        'id': row.id, 'run_id': row.run_id, 'session_id': row.session_id, 'rating': row.rating,
        'reasons': list(row.reasons_json or []),
        'reason_labels': [REASON_LABELS.get(code, code) for code in (row.reasons_json or [])],
        'comment': row.comment, 'intent': row.intent, 'has_citations': bool(row.has_citations),
        'prompt_versions': row.prompt_versions or {},
        'created_at': row.created_at.isoformat() if row.created_at else None,
        'updated_at': row.updated_at.isoformat() if row.updated_at else None,
    }
    if display_name is not None:
        data['display_name'] = display_name
    return data


@router.post('/api/feedback', status_code=201)
async def submit_feedback(body: FeedbackSubmission, request: Request, response: Response,
                          identity=Depends(current_identity)):
    response.headers['Cache-Control'] = 'no-store'
    db = database(request)
    reasons = list(dict.fromkeys(body.reasons)) if body.rating == 'down' else []
    async with db.sessions.begin() as session:
        run = await session.scalar(select(ExecutionRun).where(
            ExecutionRun.id == body.run_id, ExecutionRun.subject_id == identity.subject_id))
        if run is None:
            raise ApplicationError('FEEDBACK_RUN_NOT_FOUND', '当前账号未找到对应的回答记录。', 404)
        message = await session.scalar(select(ChatMessage).where(
            ChatMessage.run_id == body.run_id, ChatMessage.user_id == identity.subject_id,
            ChatMessage.role == 'assistant').order_by(ChatMessage.sequence.desc()).limit(1))
        meta = message.metadata_json or {} if message else {}
        if not isinstance(meta, dict): meta = {}
        existing = await session.scalar(select(AnswerFeedback).where(
            AnswerFeedback.user_id == identity.subject_id, AnswerFeedback.run_id == body.run_id).with_for_update())
        now = utcnow()
        if existing is None:
            row = AnswerFeedback(
                id=uuid4().hex[:32], user_id=identity.subject_id, run_id=body.run_id,
                session_id=run.session_id, message_id=message.id if message else None,
                rating=body.rating, reasons_json=reasons, comment=body.comment,
                intent=meta.get('intent') if isinstance(meta.get('intent'), str) else None,
                has_citations=bool(meta.get('citations')),
                prompt_versions=meta.get('prompt_versions') if isinstance(meta.get('prompt_versions'), dict) else {},
                created_at=now, updated_at=now)
            session.add(row)
        else:
            existing.rating = body.rating
            existing.reasons_json = reasons
            existing.comment = body.comment
            existing.updated_at = now
            row = existing
        await session.flush()
        return {'feedback': view(row)}


@router.get('/api/feedback/{run_id}')
async def get_feedback(run_id: str, request: Request, response: Response, identity=Depends(current_identity)):
    from pydantic import BaseModel, ConfigDict, Field
    if not isinstance(run_id, str) or not (8 <= len(run_id) <= 32) or not run_id.replace('_', '').replace('-', '').isalnum():
        raise ApplicationError('INVALID_RUN_ID', '运行标识格式无效。', 422)
    response.headers['Cache-Control'] = 'no-store'
    db = database(request)
    async with db.sessions() as session:
        row = await session.scalar(select(AnswerFeedback).where(
            AnswerFeedback.user_id == identity.subject_id, AnswerFeedback.run_id == run_id))
        return {'feedback': view(row) if row else None}


@router.get('/api/admin/feedback')
async def list_feedback(request: Request, response: Response, limit: int = Query(default=50, ge=1, le=100),
                        offset: int = Query(default=0, ge=0),
                        rating: str | None = Query(default=None, pattern=r'^(up|down)$'),
                        identity=Depends(administrator)):
    response.headers['Cache-Control'] = 'no-store'
    db = database(request)
    conditions = [AnswerFeedback.rating == rating] if rating else []
    async with db.sessions() as session:
        total = await session.scalar(select(func.count()).select_from(AnswerFeedback).where(*conditions)) or 0
        rows = (await session.execute(
            select(AnswerFeedback, User.display_name).join(User, User.id == AnswerFeedback.user_id)
            .where(*conditions).order_by(AnswerFeedback.created_at.desc(), AnswerFeedback.id.desc())
            .offset(offset).limit(limit))).all()
    return {'items': [view(row, name) for row, name in rows], 'total': total,
            'limit': limit, 'offset': offset, 'has_more': offset + len(rows) < total}
