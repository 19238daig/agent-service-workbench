"""Submit once; GET subscriptions never execute, resume or cancel a graph."""
import asyncio
import hashlib
import json
import logging
from time import monotonic
from uuid import uuid4
from sqlalchemy import func, select, text
from sqlalchemy.exc import SQLAlchemyError
from smart_cs.db.models import RunControl, RunEvent
from smart_cs.schemas.chat import ChatRequest
from smart_cs.schemas.errors import ApplicationError
from smart_cs.durable.policy import QueuePolicy
from smart_cs.durable.store import ACTIVE, append, fail, finish_queued, owned, wait_for_run

logger=logging.getLogger(__name__)

def request_hash(request,resume,expected_run_id=None):
    value={'message':'' if resume else request.message,'session_id':request.session_id,'kind':'resume' if resume else 'new','expected_run_id':expected_run_id}
    return hashlib.sha256(json.dumps(value,sort_keys=True,ensure_ascii=False).encode()).hexdigest()

def descriptor(control):
    return {'run_id':control.run_id,'session_id':control.session_id,'turn_id':control.turn_id,
        'status':control.status,'durability':'postgresql-run-events-v1','last_event_id':control.next_event_sequence-1,
        'events_url':f'/api/runs/{control.run_id}/events','can_subscribe':control.status in ACTIVE}

class RunService:
    idle_poll_seconds = 2.0
    heartbeat_seconds = 15.0

    def __init__(self, database, chat_service, *, policy=None):
        self.db = database
        self.chat = chat_service
        self.runtime = chat_service.conversations
        self.policy = policy or QueuePolicy.configured()

    async def lock_user(self, session, user_id):
        if self.db.engine.dialect.name == 'postgresql':
            # Serialize idempotency and per-user quota only for this owner.
            name = f'smart-cs:run-user:{self.db.schema or "public"}:{user_id}'
            key = int.from_bytes(hashlib.sha256(name.encode()).digest()[:8], 'big', signed=True)
            await session.execute(text('SELECT pg_advisory_xact_lock(:key)'), {'key': key})

    async def lock_queue(self, session):
        if self.db.engine.dialect.name == 'postgresql':
            # Held only around the final queue-count check and insert.
            name = f'smart-cs:run-queue:{self.db.schema or "public"}'
            key = int.from_bytes(hashlib.sha256(name.encode()).digest()[:8], 'big', signed=True)
            await session.execute(text('SELECT pg_advisory_xact_lock(:key)'), {'key': key})

    async def check_user_quota(self, session, identity):
        active = await session.scalar(select(func.count()).select_from(RunControl).where(
            RunControl.user_id == identity.subject_id, RunControl.status.in_(ACTIVE)))
        if active >= self.policy.max_active_per_user:
            raise ApplicationError('RUN_USER_ACTIVE_LIMIT', '你的账号有多轮请求正在处理。', 429, retry_after=3)

    async def check_queue_quota(self, session):
        queued = await session.scalar(select(func.count()).select_from(RunControl).where(RunControl.status == 'queued'))
        if queued >= self.policy.max_queued:
            raise ApplicationError('RUN_QUEUE_FULL', '客服等待队列已满。', 429, retry_after=3)

    async def submit(self,request,identity,*,resume=False,client_request_id=None,expected_run_id=None):
        if not identity.authenticated or self.runtime is None:raise fail('DURABLE_RUN_UNAVAILABLE','当前模式没有持久化执行器。',503)
        client_request_id=client_request_id or request.client_request_id or uuid4().hex
        sha=request_hash(request,resume,expected_run_id)
        # Per-user admission lock: different owners submit and prepare in parallel.
        async with self.db.run_user_lock(identity.subject_id), self.db.sessions.begin() as session:
            await self.lock_user(session, identity.subject_id)
            existing = await session.scalar(select(RunControl).where(
                RunControl.user_id == identity.subject_id, RunControl.client_request_id == client_request_id))
            if existing:
                await owned(session, existing.run_id, identity)
                if existing.request_hash != sha:
                    raise fail('RUN_IDEMPOTENCY_CONFLICT', '同一请求标识不能更改消息、会话或操作。')
                return descriptor(existing)
            if not identity.auth_session_id and self.db.engine.dialect.name == 'postgresql' and not self.db.schema:
                raise fail('AUTHENTICATION_REQUIRED', status=401)
            if expected_run_id:
                await owned(session, expected_run_id, identity)
            await self.check_user_quota(session, identity)
            prepared = self.chat.prepare(request, identity)
            prepared.durable = True
            await self.runtime.prepare_in_session(session, request, prepared, resume=resume, expected_run_id=expected_run_id)
            control = RunControl(run_id=prepared.run_id, user_id=identity.subject_id, session_id=prepared.session_id,
                turn_id=prepared.turn_id, auth_session_id=identity.auth_session_id, client_request_id=client_request_id,
                request_hash=sha, kind=prepared.kind, status='queued', next_event_sequence=1)
            # Expensive preparation happens before this short global queue-slot lock.
            await self.lock_queue(session)
            await self.check_queue_quota(session)
            session.add(control)
            await session.flush()
            await append(session, control, {'type': 'queued', 'run_id': prepared.run_id, 'session_id': prepared.session_id,
                'turn_id': prepared.turn_id, 'request_id': prepared.ids.request_id, 'trace_id': prepared.ids.trace_id,
                'status': 'queued', 'persistence': self.runtime.store.backend})
            return descriptor(control)
    async def detail(self,run_id,identity):
        async with self.db.sessions() as s:
            control=await owned(s,run_id,identity)
            result=descriptor(control)
            event=await s.scalar(select(RunEvent).where(RunEvent.run_id==run_id,RunEvent.event_type.in_(['complete','error'])).order_by(RunEvent.sequence.desc()).limit(1))
            return {**result,'result_event':event.payload if event else None,'cancellation_requested':control.status=='cancel_requested'}
    async def by_request(self,client_request_id,identity):
        async with self.db.sessions() as s:
            control=await s.scalar(select(RunControl).where(RunControl.user_id==identity.subject_id,RunControl.client_request_id==client_request_id))
            if control is None:raise fail('RUN_NOT_FOUND','未找到已提交的运行。',404)
        return await self.detail(control.run_id,identity)
    async def cancel(self,run_id,identity):
        async with self.db.sessions.begin() as s:
            control=await owned(s,run_id,identity,lock=True)
            if control.status not in ACTIVE:raise fail('RUN_ALREADY_TERMINAL','此运行已结束；已提交结果保留。')
            if control.status=='cancel_requested':return descriptor(control)
            if control.status=='queued':
                # No graph or model has started; publish cancellation atomically.
                await finish_queued(s, control, 'RUN_CANCELLED')
            else:
                control.status='cancel_requested';control.cancel_code='RUN_CANCELLED'
                await append(s,control,{'type':'cancellation_requested','run_id':run_id,'status':'cancel_requested'})
            return descriptor(control)
    async def page(self,run_id,identity,after):
        async with self.db.sessions() as s:
            control=await owned(s,run_id,identity)
            if after>=control.next_event_sequence:raise fail('RUN_CURSOR_AHEAD','事件游标超出此运行的范围。',400)
            events=(await s.scalars(select(RunEvent).where(RunEvent.run_id==run_id,RunEvent.sequence>after).order_by(RunEvent.sequence).limit(100))).all()
            return descriptor(control),[{'id':e.sequence,'event':e.event_type,'data':e.payload} for e in events]
    async def subscribe(self,run_id,identity,after=0):
        cursor=after;terminal_sent=False;last_heartbeat=monotonic()
        def failure(code,category,retryable,stage,http_status,message):
            logger.warning('run subscription failed: run_id=%s category=%s code=%s',run_id,category,code)
            return 'event: subscription_error\ndata: '+json.dumps({'type':'subscription_error','code':code,'category':category,
                'retryable':retryable,'stage':stage,'http_status':http_status,'message':message},ensure_ascii=False)+'\n\n'
        while True:
            try:
                # StreamingResponse cancels its AnyIO scope on disconnect. Let a
                # short read finish/close its SQL connection before propagating it.
                read=asyncio.create_task(self.page(run_id,identity,cursor))
                try:state,events=await asyncio.shield(read)
                except asyncio.CancelledError:
                    import anyio
                    with anyio.CancelScope(shield=True):
                        try:await asyncio.shield(read)
                        except Exception:pass
                    raise
            except ApplicationError as error:
                if error.code=='RUN_NOT_FOUND':
                    yield failure(error.code,'not_found',False,'read',error.status_code,error.message)
                elif error.code.startswith('RUN_CURSOR'):
                    yield failure(error.code,'cursor',False,'read',error.status_code,error.message)
                elif error.code in {'RUN_AUTHORIZATION_CHANGED','UNAUTHENTICATED'}:
                    yield failure(error.code,'authorization',False,'read',error.status_code,error.message)
                else:
                    yield failure('SUBSCRIPTION_REJECTED','application',False,'read',error.status_code,'订阅不可用，请重新登录或查询运行状态。')
                return
            except (SQLAlchemyError,OSError) as error:
                logger.warning('run subscription storage error: run_id=%s type=%s',run_id,type(error).__name__)
                yield failure('SUBSCRIPTION_STORAGE_UNAVAILABLE','storage',True,'read',503,'订阅暂时不可用，请稍后重新连接或查询运行状态。')
                return
            except (asyncio.TimeoutError,TimeoutError):
                yield failure('SUBSCRIPTION_TIMEOUT','timeout',True,'read',504,'订阅读取超时，请稍后重新连接或查询运行状态。')
                return
            except Exception as error:
                logger.warning('run subscription unexpected error: run_id=%s type=%s',run_id,type(error).__name__)
                yield failure('SUBSCRIPTION_FAILED','unexpected',True,'read',500,'订阅不可用，请重新登录或查询运行状态。')
                return
            for event in events:
                cursor=event['id']
                if event['event'] in {'complete','error'}:terminal_sent=True
                yield f"id: {cursor}\nevent: {event['event']}\ndata: "+json.dumps(event['data'],ensure_ascii=False)+'\n\n'
            if events:
                last_heartbeat=monotonic()
            if state['status'] not in ACTIVE and cursor==state['last_event_id']:
                if not terminal_sent:yield 'event: stream_end\ndata: '+json.dumps({'type':'stream_end','status':state['status'],'last_event_id':cursor})+'\n\n'
                return
            if events:continue
            now=monotonic()
            if now-last_heartbeat>=self.heartbeat_seconds:
                yield ': heartbeat\n\n';last_heartbeat=now
            remaining=max(0.0,self.heartbeat_seconds-(monotonic()-last_heartbeat))
            await wait_for_run(run_id,min(self.idle_poll_seconds,remaining) if remaining>0 else 0.01)
