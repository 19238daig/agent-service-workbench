"""Small, owner-scoped resource pointers kept in the conversation checkpoint."""
import re

from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError

from smart_cs.db.models import ChatMessage
from smart_cs.services.access import principal_context


MAX_REFERENCES_PER_KIND = 4
LEGACY_HISTORY_LIMIT = 12
ID_PATTERNS = {
    'order': re.compile(r'(?<![A-Za-z0-9_-])(ORDER-[A-Za-z0-9_-]{1,58})(?![A-Za-z0-9_-])|订单(?:编号|号)?\s*[:：]?\s*([A-Za-z0-9][A-Za-z0-9_-]{0,63})(?![A-Za-z0-9_-])', re.I),
    'ticket': re.compile(r'(?<![A-Za-z0-9_-])(TK-[A-Za-z0-9_-]{1,37})(?![A-Za-z0-9_-])|工单(?:编号|号)?\s*[:：]?\s*([A-Za-z0-9][A-Za-z0-9_-]{0,39})(?![A-Za-z0-9_-])', re.I),
}
POINTERS = {
    'order': re.compile(r'(?:这|那|前一|上一)笔|(?:这|那)个订单|(?:这|那|该|上述|刚才(?:提到)?的?)订单'),
    'ticket': re.compile(r'(?:这|那|前一|上一)张(?:工单)?|(?:这|那)个工单|(?:这|那|该|上述|刚才(?:提到)?的?)工单'),
}
RESOURCE_BY_TOOL = {'order_query': 'order', 'order_eligibility': 'order', 'ticket_query': 'ticket', 'ticket_events': 'ticket'}


def scoped_references(state):
    identity = principal_context.get()
    if not identity or not identity.authenticated or not state.get('session_id'):
        return {}
    expected = {'owner': identity.subject_id, 'session': state['session_id']}
    saved = state.get('resource_references')
    if isinstance(saved, dict) and isinstance(saved.get('entries'), list) and all(saved.get(key) == value for key, value in expected.items()):
        return {**expected, 'entries': list(saved['entries'])}
    return {**expected, 'entries': []}


def record(refs, kind, identifiers, source, message_id, verified_turn=None):
    if not refs or not message_id:
        return
    entries = refs['entries']
    for identifier in dict.fromkeys(identifiers):
        limit = 64 if kind == 'order' else 40
        if not isinstance(identifier, str) or not 0 < len(identifier) <= limit or not re.fullmatch(r'[A-Za-z0-9_-]+', identifier):
            continue
        prior = next((r for r in entries if r['kind'] == kind and r['id'] == identifier), None)
        if prior:
            entries.remove(prior)
        entries.append({'kind': kind, 'id': identifier, 'source': source, 'message_id': message_id,
                        'verified_turn': verified_turn or (prior or {}).get('verified_turn')})
        same_kind = [r for r in entries if r['kind'] == kind]
        if len(same_kind) > MAX_REFERENCES_PER_KIND:
            entries.remove(same_kind[0])


def mentions(kind, text):
    return [m.group(1) or m.group(2) for m in ID_PATTERNS[kind].finditer(text)]


def observe_message(refs, text, message_id):
    for kind in ID_PATTERNS:
        record(refs, kind, mentions(kind, text), 'message', message_id)


async def prepare_references(state, database, query):
    refs = scoped_references(state)
    if not refs:
        return {}
    saved = state.get('resource_references')
    if (not isinstance(saved, dict) or not isinstance(saved.get('entries'), list)) and database is not None:
        # Old checkpoints lack provenance. Read a bounded window of this account's
        # submitted questions and reviewed replies. All extracted IDs remain candidates.
        stmt = (select(ChatMessage.id, ChatMessage.content).where(
            ChatMessage.user_id == refs['owner'], ChatMessage.session_id == refs['session'],
            ChatMessage.id != state.get('user_message_id', ''),
            (ChatMessage.role == 'user') | ((ChatMessage.role == 'assistant') & (ChatMessage.source == 'reviewed_final')))
            .order_by(ChatMessage.sequence.desc()).limit(LEGACY_HISTORY_LIMIT))
        try:
            async with database.sessions() as session:
                rows = (await session.execute(stmt)).all()
        except SQLAlchemyError:
            # A missing history lookup leaves the pointer unresolved. The main
            # turn can still answer a request with an explicit resource ID.
            rows = []
        for message_id, content in reversed(rows):
            observe_message(refs, content, message_id)
    observe_message(refs, query, state.get('user_message_id') or state.get('turn_id'))
    return refs


def bind_reference(refs, kind, text, proposed=None):
    """Return (is a singular reference, selected ID). None means ask for the ID."""
    if not POINTERS[kind].search(text):
        return False, proposed
    explicit = set(mentions(kind, text))
    if proposed and re.search(r'(?<![A-Za-z0-9_-])' + re.escape(proposed) + r'(?![A-Za-z0-9_-])', text):
        explicit.add(proposed)
    candidates = explicit or {r['id'] for r in refs.get('entries', []) if r['kind'] == kind}
    return True, next(iter(candidates)) if len(candidates) == 1 else None


def reference_hint(refs, question):
    hints = []
    for kind, label in [('order', '订单'), ('ticket', '工单')]:
        if POINTERS[kind].search(question):
            count = sum(r['kind'] == kind for r in refs.get('entries', []))
            hints.append(f'{label}候选数 {count}')
    return '。'.join(hints)


def remember_tool_result(refs, name, data, arguments, state):
    if not refs or data is None:
        return
    if name == 'order_query':
        kind, ids = 'order', [row['order_id'] for row in data]
    elif name == 'order_eligibility':
        kind, ids = 'order', [data['order_id']]
    elif name == 'ticket_list':
        kind, ids = 'ticket', [row['ticket_id'] for row in data['tickets']]
    elif name in {'ticket_events', 'ticket_query'}:
        kind, ids = 'ticket', [arguments.get('ticket_id')]
    else:
        return
    record(refs, kind, ids, name, state.get('user_message_id') or state.get('turn_id'), state.get('turn_id'))
