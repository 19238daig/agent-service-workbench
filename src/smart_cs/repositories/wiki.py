"""Database access for LLM Wiki topics, revisions, evidence and audit events."""
from __future__ import annotations

from datetime import datetime, timezone
from uuid import uuid4

from sqlalchemy import select, func

from smart_cs.db.models import (
    RetrievalIndex, WikiClaim, WikiEvent, WikiEvidence, WikiLink, WikiRevision,
    WikiTerm, WikiTopic,
)
from smart_cs.schemas.errors import ApplicationError


def now():
    return datetime.now(timezone.utc)


async def get_topic(session, topic_id: str, *, lock: bool = False) -> WikiTopic | None:
    query = select(WikiTopic).where(WikiTopic.id == topic_id)
    if lock:
        query = query.with_for_update()
    return await session.scalar(query)


async def get_topic_by_key(session, domain: str, scope: str, topic_key: str, *, lock: bool = False) -> WikiTopic | None:
    query = select(WikiTopic).where(WikiTopic.domain == domain, WikiTopic.scope == scope, WikiTopic.topic_key == topic_key)
    if lock:
        query = query.with_for_update()
    return await session.scalar(query)


async def list_topics(session, *, domain: str | None = None) -> list[WikiTopic]:
    query = select(WikiTopic)
    if domain:
        query = query.where(WikiTopic.domain == domain)
    return list((await session.scalars(query.order_by(WikiTopic.updated_at.desc(), WikiTopic.id))).all())


async def create_topic(session, *, domain: str, topic_key: str, selector: dict) -> WikiTopic:
    topic = WikiTopic(id=uuid4().hex, domain=domain, topic_key=topic_key, scope='public',
                      selector_json=selector, active_revision_id=None, lock_version=1,
                      created_at=now(), updated_at=now())
    session.add(topic)
    await session.flush()
    return topic


async def get_revision(session, revision_id: str, *, lock: bool = False) -> WikiRevision | None:
    query = select(WikiRevision).where(WikiRevision.id == revision_id)
    if lock:
        query = query.with_for_update()
    return await session.scalar(query)


async def revisions_for_topic(session, topic_id: str) -> list[WikiRevision]:
    return list((await session.scalars(select(WikiRevision).where(
        WikiRevision.topic_id == topic_id).order_by(WikiRevision.revision_no.desc()))).all())


async def next_revision_no(session, topic_id: str) -> int:
    current = await session.scalar(select(func.max(WikiRevision.revision_no)).where(WikiRevision.topic_id == topic_id))
    return (current or 0) + 1


async def find_dedupe(session, topic_id: str, input_hash: str, compiler_hash: str, base_revision_key: str):
    return await session.scalar(select(WikiRevision).where(
        WikiRevision.topic_id == topic_id, WikiRevision.input_hash == input_hash,
        WikiRevision.compiler_hash == compiler_hash, WikiRevision.base_revision_key == base_revision_key))


async def find_compiled_reusable(session, topic_id: str, input_hash: str, compiler_hash: str):
    return await session.scalar(select(WikiRevision).where(
        WikiRevision.topic_id == topic_id, WikiRevision.input_hash == input_hash,
        WikiRevision.compiler_hash == compiler_hash,
        WikiRevision.status.in_(['in_review', 'published', 'superseded', 'blocked'])).order_by(
        WikiRevision.revision_no.desc()).limit(1))


async def find_manual_request(session, topic_id: str, request_id: str):
    return await session.scalar(select(WikiRevision).where(
        WikiRevision.topic_id == topic_id, WikiRevision.manual_request_id == request_id))


async def revision_graph(session, revision_id: str) -> dict:
    claims = list((await session.scalars(select(WikiClaim).where(
        WikiClaim.revision_id == revision_id).order_by(WikiClaim.position, WikiClaim.claim_key))).all())
    claim_ids = [claim.id for claim in claims]
    evidence = list((await session.scalars(select(WikiEvidence).where(
        WikiEvidence.claim_id.in_(claim_ids)).order_by(WikiEvidence.position, WikiEvidence.id))).all()) if claim_ids else []
    terms = list((await session.scalars(select(WikiTerm).where(
        WikiTerm.revision_id == revision_id).order_by(WikiTerm.term_type, WikiTerm.normalized_term))).all())
    links = list((await session.scalars(select(WikiLink).where(
        WikiLink.revision_id == revision_id).order_by(WikiLink.relation, WikiLink.target_topic_id))).all())
    return {'claims': claims, 'evidence': evidence, 'terms': terms, 'links': links}


async def add_revision_graph(session, revision: WikiRevision, *, claims: list[dict], evidence_by_claim: list[list[dict]],
                             terms: list[dict], links: list[dict]) -> None:
    session.add(revision)
    await session.flush()
    for claim_data, evidence_items in zip(claims, evidence_by_claim):
        claim = WikiClaim(id=uuid4().hex, revision_id=revision.id, claim_key=claim_data['key'],
                          position=claim_data.get('position', 0), statement=claim_data['statement'],
                          conditions_json=claim_data.get('conditions') or [],
                          exceptions_json=claim_data.get('exceptions') or [],
                          conflict_state=claim_data.get('conflict_state', 'none'))
        session.add(claim)
        await session.flush()
        for index, item in enumerate(evidence_items):
            session.add(WikiEvidence(
                id=uuid4().hex, claim_id=claim.id, position=index,
                document_id=item['document_id'], chunk_id=item['chunk_id'],
                document_version=item['document_version'],
                document_fingerprint=item['document_fingerprint'],
                chunk_hash=item['chunk_hash'], quote=item['quote'],
                start_offset=item['start_offset'], end_offset=item['end_offset'],
                locator_json=item['locator_json']))
    for term in terms:
        session.add(WikiTerm(revision_id=revision.id, normalized_term=term['normalized_term'],
                             term_type=term['term_type']))
    for link in links:
        session.add(WikiLink(revision_id=revision.id, target_topic_id=link['target_topic_id'],
                             relation=link['relation']))


async def add_event(session, *, topic_id: str, revision_id: str | None, actor_id: str | None,
                    event_type: str, reason_code: str | None = None, request_id: str | None = None,
                    payload: dict | None = None, created_at=None) -> WikiEvent:
    event = WikiEvent(id=uuid4().hex, topic_id=topic_id, revision_id=revision_id, actor_id=actor_id,
                      event_type=event_type, reason_code=reason_code, request_id=request_id,
                      payload=payload or {}, created_at=created_at or now())
    session.add(event)
    return event


async def find_event_request(session, topic_id: str, event_type: str, request_id: str):
    return await session.scalar(select(WikiEvent).where(
        WikiEvent.topic_id == topic_id, WikiEvent.event_type == event_type,
        WikiEvent.request_id == request_id))


async def list_events(session, *, topic_id: str | None = None, revision_id: str | None = None,
                      limit: int = 100) -> list[WikiEvent]:
    query = select(WikiEvent)
    if topic_id is not None:
        query = query.where(WikiEvent.topic_id == topic_id)
    if revision_id is not None:
        query = query.where(WikiEvent.revision_id == revision_id)
    return list((await session.scalars(query.order_by(WikiEvent.created_at.desc(), WikiEvent.id).limit(limit))).all())


async def active_index(session) -> RetrievalIndex | None:
    return await session.scalar(select(RetrievalIndex).where(RetrievalIndex.active.is_(True)))


async def matching_terms(session, *, collections: tuple[str, ...], active_index_id: str):
    """SQL prefilter: public topic, active revision, published, domain and active index."""
    rows = (await session.execute(select(WikiTerm, WikiTopic, WikiRevision).join(
        WikiRevision, WikiRevision.id == WikiTerm.revision_id).join(
        WikiTopic, WikiTopic.id == WikiRevision.topic_id).where(
        WikiTopic.scope == 'public',
        WikiTopic.active_revision_id == WikiRevision.id,
        WikiRevision.status == 'published',
        WikiRevision.index_id == active_index_id,
        WikiTopic.domain.in_(collections)))).all()
    return rows


async def terms_for_revision(session, revision_id: str) -> list[WikiTerm]:
    return list((await session.scalars(select(WikiTerm).where(WikiTerm.revision_id == revision_id))).all())
