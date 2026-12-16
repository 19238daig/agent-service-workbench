from sqlalchemy import select
from smart_cs.db.models import ChatSession
from smart_cs.repositories.conversations import ConversationRepository
from smart_cs.schemas.errors import ApplicationError


async def owned_session(database, session_id, identity):
    async with database.sessions() as session:
        row=await session.scalar(select(ChatSession).where(ChatSession.id==session_id,ChatSession.user_id==identity.subject_id))
    if row is None:
        raise ApplicationError('SESSION_NOT_FOUND','当前账号未找到此会话。',404)
    return row


async def prepare_session(database, request, identity):
    if request.session_id:
        row=await owned_session(database,request.session_id,identity)
        if row.status != 'active':
            raise ApplicationError('SESSION_ARCHIVED','此会话已归档，请新建对话。',409)
        return row.id
    return await ConversationRepository(database).create(identity.subject_id,request.message[:200])


async def rename_session(database, session_id, title, identity):
    cleaned=title.strip()
    if not 1 <= len(cleaned) <= 60 or any(ord(char) < 32 for char in cleaned):
        raise ApplicationError('INVALID_SESSION_TITLE','对话标题需为 1–60 个字符。',422)
    async with database.sessions.begin() as session:
        row=await session.scalar(select(ChatSession).where(ChatSession.id==session_id,ChatSession.user_id==identity.subject_id).with_for_update())
        if row is None:
            raise ApplicationError('SESSION_NOT_FOUND','当前账号未找到此会话。',404)
        if row.status != 'active':
            raise ApplicationError('SESSION_ARCHIVED','此会话已归档，无法重命名。',409)
        row.title=cleaned
        await session.flush()
        return {'id':row.id,'title':row.title,'status':row.status,'updated_at':row.updated_at.isoformat()}


async def archive_session(database, session_id, identity):
    async with database.sessions.begin() as session:
        row=await session.scalar(select(ChatSession).where(ChatSession.id==session_id,ChatSession.user_id==identity.subject_id).with_for_update())
        if row is None:
            raise ApplicationError('SESSION_NOT_FOUND','当前账号未找到此会话。',404)
        if row.active_run_id:
            raise ApplicationError('SESSION_BUSY','会话仍在处理中，请完成后再删除。',409)
        if row.status != 'archived':
            row.status='archived'
            await session.flush()
        return {'id':row.id,'status':row.status}
