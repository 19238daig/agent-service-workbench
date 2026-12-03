"""Process-level test worker for a dedicated PostgreSQL verification schema."""
import asyncio
import json
import os
import sys
from types import SimpleNamespace

from smart_cs.db.database import Database
from smart_cs.durable.policy import QueuePolicy
from smart_cs.durable.service import RunService
from smart_cs.persistence.context import GRAPH_VERSION
from smart_cs.persistence.conversations import ConversationRuntime
from smart_cs.repositories.runs import DatabaseRunRepository
from smart_cs.schemas.chat import ChatRequest
from smart_cs.schemas.errors import ApplicationError
from smart_cs.schemas.identity import IdentityContext
from smart_cs.services.chat import ChatService


async def main(owner, user_limit, queue_limit, key):
    db = Database(os.environ['DATABASE_URL'], schema=os.environ['AUTH_VERIFY_SCHEMA'])
    graph = SimpleNamespace(config={'metadata': {'graph_version': GRAPH_VERSION}})
    repository = DatabaseRunRepository(db)
    runtime = ConversationRuntime(db, SimpleNamespace(backend='postgresql'), graph, repository)
    runs = RunService(db, ChatService(graph, None, repository, None, runtime),
                      policy=QueuePolicy(int(user_limit), int(queue_limit)))
    identity = IdentityContext(subject_id=owner, authenticated=True, mode='authenticated_session')
    try:
        await db.initialize()
        print('ready', flush=True)
        result = await runs.submit(ChatRequest(message='concurrent admission', client_request_id=key), identity)
        print(json.dumps({'owner': owner, 'run_id': result['run_id']}))
    except ApplicationError as error:
        print(json.dumps({'code': error.code}))
    finally:
        await db.close()


if __name__ == '__main__':
    asyncio.run(main(*sys.argv[1:]))
