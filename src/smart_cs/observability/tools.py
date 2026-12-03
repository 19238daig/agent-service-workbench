"""Persist bounded business outcomes without copying arguments or result bodies."""
import logging
from time import perf_counter
from uuid import uuid4

from smart_cs.db.models import ToolCallRecord
from smart_cs.observability.context import correlation, run_context
from smart_cs.schemas.errors import ApplicationError

REASONS = frozenset({
    'AUTHENTICATION_REQUIRED', 'AUTHORIZATION_CHANGED', 'FORBIDDEN', 'INVALID_PAGINATION',
    'INVALID_ORDER_ID', 'ORDER_NOT_FOUND', 'INVALID_TICKET_ID', 'TICKET_NOT_FOUND',
    'INVALID_STATUS', 'INVALID_STATUS_GROUP', 'TICKET_VERSION_CONFLICT', 'TICKET_TRANSITION_NOT_ALLOWED',
    'ACTION_NOT_FOUND', 'ACTION_RESULT_NOT_FOUND', 'ACTION_BINDING_MISMATCH', 'ACTION_STALE',
    'ACTION_EXPIRED', 'ACTION_REJECTED', 'APPROVAL_REQUIRED', 'APPROVAL_EXPIRED', 'RUN_CANCELLED',
    'REFUND_RESERVATION_INVALID', 'EXECUTION_RECEIPT_INVALID', 'REQUEST_EXCEEDS_MAXIMUM',
    'REQUIRED_SLOTS_MISSING', 'INVALID_AMOUNT', 'AMOUNT_NOT_APPLICABLE', 'INVALID_TOOL_ARGUMENTS',
    'NO_REFUND_BALANCE', 'WINDOW_EXPIRED', 'ORDER_CANCELLED', 'CONDITION_NOT_INTACT',
})


class BusinessCall:
    def __init__(self, operation, phase):
        self.id = uuid4().hex
        self.operation = operation
        self.phase = phase
        self.started = perf_counter()
        self.action_id = None
        current = run_context.get()
        self.request_id = current.request_id if current else correlation().request_id
        self.run_id = current.run_id if current else None

    def add(self, session, outcome, reason=None):
        session.add(ToolCallRecord(id=self.id, request_id=self.request_id, run_id=self.run_id,
            action_id=self.action_id, operation=self.operation, phase=self.phase, outcome=outcome,
            reason_code=reason if reason in REASONS else 'TOOL_DEPENDENCY_FAILED' if outcome == 'failed' else None,
            duration_ms=round((perf_counter() - self.started) * 1000, 3)))

    async def record(self, database, outcome, reason=None):
        if database is None:
            return
        try:
            async with database.sessions.begin() as session:
                # If the connection failed during commit, preserve any outcome
                # that was already committed with this exact tool invocation.
                if self.phase != 'execution' or await session.get(ToolCallRecord, self.id) is None:
                    self.add(session, outcome, reason)
        except Exception as error:
            # A read or a rejected call cannot be made to look like a business write
            # solely because the observability store was unavailable.
            logging.getLogger(__name__).warning('Tool outcome unavailable: %s', type(error).__name__)

    async def failure(self, database, error):
        if isinstance(error, ApplicationError) and error.status_code in {400, 401, 403, 404, 409, 422}:
            outcome = 'empty' if self.phase == 'read' and error.code in {'ORDER_NOT_FOUND', 'TICKET_NOT_FOUND', 'ACTION_RESULT_NOT_FOUND'} else 'denied'
            await self.record(database, outcome, error.code)
        else:
            await self.record(database, 'failed', getattr(error, 'code', None))


def read_outcome(value):
    if getattr(value, 'decision', None) == 'denied' or isinstance(value, dict) and value.get('decision') == 'denied':
        return 'denied'
    if isinstance(value, dict):
        return 'empty' if any(key in value and not value[key] for key in ('tickets', 'events')) else 'hit'
    if value is None or isinstance(value, list) and not value or hasattr(value, 'orders') and not value.orders:
        return 'empty'
    return 'hit'


async def observe_read(database, operation, read):
    call = BusinessCall(operation, 'read')
    try:
        result = await read
    except Exception as error:
        await call.failure(database, error)
        raise
    if operation == 'ticket_receipt':
        call.action_id = result['action_id']
        await call.record(database, 'replayed')
    else:
        reason = result.reason_codes[0] if getattr(result, 'reason_codes', None) else None
        await call.record(database, read_outcome(result), reason)
    return result
