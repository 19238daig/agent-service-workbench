"""Administrative LLM Wiki review, publication, rollback and withdrawal."""
from __future__ import annotations

from uuid import uuid4

from sqlalchemy import select

from smart_cs.db.models import WikiRevision, WikiTopic, utcnow
from smart_cs.retrieval.indexes import publication_lock
from smart_cs.repositories import wiki as wiki_repo
from smart_cs.schemas.errors import ApplicationError
from smart_cs.schemas.wiki import (
    WikiManualRevisionRequest, WikiPublishRequest, WikiTopicCreate, WikiWithdrawRequest,
    normalize_term,
)
from smart_cs.services.knowledge_admin import admin_actor, fail
from smart_cs.services.wiki_inputs import (
    build_public_input_snapshot, canonical_selector, content_hash, stable_digest,
    topic_selector, unclassified_source_families, validate_content, validate_revision_dependencies,
)
from smart_cs.retrieval.policy import business_date


def _error_from_reasons(reasons: list[str], code: str = 'WIKI_REVISION_STALE'):
    detail = ','.join(reasons[:6]) if reasons else 'UNKNOWN'
    return ApplicationError(code, f'主题页依赖或内容校验未通过（{detail}），请重新构建或修订。', 409)


def _validation_from_body(revision: WikiRevision) -> tuple[list[dict], list[dict], list[str]]:
    body = revision.body_json or {}
    validation = body.get('validation') or {}
    return (list(validation.get('errors') or []), list(validation.get('warnings') or []),
            list(validation.get('conflict_keys') or []))


def _conflict_keys_from_body(revision: WikiRevision) -> set[str]:
    keys = set()
    for claim in (revision.body_json or {}).get('claims') or []:
        if claim.get('conflict_state') in {'conflict', 'unresolved'}:
            keys.add(claim.get('key'))
    return keys


def _revision_summary(revision: WikiRevision) -> dict:
    body = revision.body_json or {}
    validation = body.get('validation') or {}
    return {
        'id': revision.id, 'topic_id': revision.topic_id, 'revision_no': revision.revision_no,
        'base_revision_id': revision.base_revision_id, 'revision_kind': revision.revision_kind,
        'index_id': revision.index_id, 'status': revision.status, 'title': revision.title,
        'content_hash': revision.content_hash, 'input_hash': revision.input_hash,
        'compiler_hash': revision.compiler_hash, 'job_id': revision.job_id,
        'manual_request_id': revision.manual_request_id, 'review_note': revision.review_note,
        'created_by': revision.created_by, 'created_at': revision.created_at,
        'published_at': revision.published_at,
        'validation_errors': list(validation.get('errors') or []),
        'validation_warnings': list(validation.get('warnings') or []),
        'claim_count': len(body.get('claims') or []),
        'document_count': (revision.input_manifest_json or {}).get('document_count', 0),
    }


def _event_summary(event) -> dict:
    return {'id': event.id, 'topic_id': event.topic_id, 'revision_id': event.revision_id,
            'actor_id': event.actor_id, 'event_type': event.event_type,
            'reason_code': event.reason_code, 'request_id': event.request_id,
            'created_at': event.created_at}


def _claim_view(claim, evidence_rows: list) -> dict:
    evidence = []
    for row in evidence_rows:
        locator = row.locator_json or {}
        evidence.append({
            'id': row.id, 'chunk_id': row.chunk_id, 'document_id': row.document_id,
            'document_version': row.document_version, 'document_fingerprint': row.document_fingerprint,
            'chunk_hash': row.chunk_hash, 'quote': row.quote,
            'start_offset': row.start_offset, 'end_offset': row.end_offset,
            'locator': locator, 'source': locator.get('source'), 'title': locator.get('title'),
            'page': locator.get('page'), 'heading': locator.get('heading'),
        })
    return {'id': claim.id, 'key': claim.claim_key, 'position': claim.position,
            'statement': claim.statement, 'conditions': list(claim.conditions_json or []),
            'exceptions': list(claim.exceptions_json or []),
            'conflict_state': claim.conflict_state, 'evidence': evidence}


def _diff_view(current: WikiRevision, base: WikiRevision | None) -> dict:
    if base is None:
        return {'base_revision_id': None, 'title': {'before': None, 'after': current.title, 'changed': False},
                'aliases': {'added': list((current.body_json or {}).get('aliases') or []), 'removed': []},
                'claims': [{'key': claim.get('key'), 'change': 'added', 'after': claim.get('statement')}
                           for claim in (current.body_json or {}).get('claims') or []],
                'related_topics': {'added': [], 'removed': []}}
    cur_body = current.body_json or {}
    base_body = base.body_json or {}
    cur_claims = {claim.get('key'): claim for claim in cur_body.get('claims') or []}
    base_claims = {claim.get('key'): claim for claim in base_body.get('claims') or []}
    changes = []
    for key in list(dict.fromkeys([*base_claims, *cur_claims])):
        before, after = base_claims.get(key), cur_claims.get(key)
        if before is None:
            changes.append({'key': key, 'change': 'added', 'after': after.get('statement'), 'before': None})
        elif after is None:
            changes.append({'key': key, 'change': 'removed', 'before': before.get('statement'), 'after': None})
        else:
            fields = ['statement', 'conditions', 'exceptions']
            before_sig = [before.get(field) for field in fields]
            after_sig = [after.get(field) for field in fields]
            before_ev = [(ev.get('chunk_id'), ev.get('quote'), ev.get('start_offset'), ev.get('end_offset'))
                         for ev in before.get('evidence') or []]
            after_ev = [(ev.get('chunk_id'), ev.get('quote'), ev.get('start_offset'), ev.get('end_offset'))
                        for ev in after.get('evidence') or []]
            changed = before_sig != after_sig or before_ev != after_ev
            changes.append({'key': key, 'change': 'changed' if changed else 'unchanged',
                            'before': before.get('statement'), 'after': after.get('statement'),
                            'evidence_changed': before_ev != after_ev})
    cur_aliases = list(cur_body.get('aliases') or [])
    base_aliases = list(base_body.get('aliases') or [])
    cur_related = list(cur_body.get('related_topics') or [])
    base_related = list(base_body.get('related_topics') or [])
    return {
        'base_revision_id': base.id, 'base_revision_no': base.revision_no,
        'title': {'before': base.title, 'after': current.title, 'changed': base.title != current.title},
        'aliases': {'added': [a for a in cur_aliases if a not in base_aliases],
                    'removed': [a for a in base_aliases if a not in cur_aliases]},
        'claims': changes,
        'related_topics': {'added': [a for a in cur_related if a not in base_related],
                           'removed': [a for a in base_related if a not in cur_related]},
    }


def _publish_blockers(revision: WikiRevision, active: WikiRevision | None, dependency: dict) -> list[str]:
    blockers = []
    if revision.status in {'blocked', 'withdrawn', 'stale', 'draft'}:
        blockers.append(f'WIKI_REVISION_{revision.status.upper()}')
    if active is not None and active.id == revision.id and revision.status == 'published':
        blockers.append('WIKI_ALREADY_ACTIVE')
    if _conflict_keys_from_body(revision):
        blockers.append('WIKI_CONFLICT_UNRESOLVED')
    if not dependency.get('valid'):
        blockers.extend(dependency.get('reasons') or ['WIKI_DEPENDENCY_STALE'])
    return sorted(set(blockers))


async def _revision_detail(session, revision: WikiRevision, topic: WikiTopic, *, active_index, day) -> dict:
    graph = await wiki_repo.revision_graph(session, revision.id)
    evidence_by_claim: dict[str, list] = {}
    for row in graph['evidence']:
        evidence_by_claim.setdefault(row.claim_id, []).append(row)
    body_claims = {claim.get('key'): claim for claim in (revision.body_json or {}).get('claims') or []}
    claims = []
    for claim in graph['claims']:
        view = _claim_view(claim, evidence_by_claim.get(claim.id, []))
        raw = body_claims.get(claim.claim_key) or {}
        view['unresolved_evidence'] = list(raw.get('unresolved_evidence') or [])
        claims.append(view)
    if not claims:
        for position, raw in enumerate((revision.body_json or {}).get('claims') or []):
            claims.append({'id': None, 'key': raw.get('key'), 'position': position,
                           'statement': raw.get('statement'), 'conditions': raw.get('conditions') or [],
                           'exceptions': raw.get('exceptions') or [],
                           'conflict_state': raw.get('conflict_state', 'none'),
                           'evidence': raw.get('evidence') or [],
                           'unresolved_evidence': raw.get('unresolved_evidence') or []})
    dependency = await validate_revision_dependencies(session, revision, topic, index=active_index, day=day)
    active = await wiki_repo.get_revision(session, topic.active_revision_id) if topic.active_revision_id else None
    revisions = await wiki_repo.revisions_for_topic(session, topic.id)
    base = None
    if revision.base_revision_id:
        base = await wiki_repo.get_revision(session, revision.base_revision_id)
    elif revision.revision_no > 1:
        lower = [item for item in revisions if item.revision_no < revision.revision_no]
        base = max(lower, key=lambda item: item.revision_no) if lower else None
    errors, warnings, conflict_keys = _validation_from_body(revision)
    links = [{'target_topic_id': link.target_topic_id, 'relation': link.relation}
             for link in graph['links']]
    if links:
        targets = list((await session.scalars(select(WikiTopic).where(
            WikiTopic.id.in_([link['target_topic_id'] for link in links])))).all())
        by_id = {row.id: row for row in targets}
        for link in links:
            target = by_id.get(link['target_topic_id'])
            link['target_topic_key'] = target.topic_key if target else None
    events = await wiki_repo.list_events(session, topic_id=topic.id, limit=100)
    active_index_id = active_index.id if active_index else None
    blockers = _publish_blockers(revision, active, dependency)
    if active_index is None:
        blockers.append('ACTIVE_VECTOR_INDEX_MISSING')
    return {
        'revision': _revision_summary(revision),
        'topic': {
            'id': topic.id, 'domain': topic.domain, 'topic_key': topic.topic_key, 'scope': topic.scope,
            'selector': topic.selector_json, 'active_revision_id': topic.active_revision_id,
            'lock_version': topic.lock_version, 'created_at': topic.created_at, 'updated_at': topic.updated_at,
        },
        'body': {'title': (revision.body_json or {}).get('title', revision.title),
                 'aliases': (revision.body_json or {}).get('aliases') or [],
                 'related_topics': (revision.body_json or {}).get('related_topics') or [],
                 'open_questions': (revision.body_json or {}).get('open_questions') or []},
        'claims': claims,
        'terms': [{'normalized_term': term.normalized_term, 'term_type': term.term_type} for term in graph['terms']],
        'links': links,
        'validation': {'errors': errors, 'warnings': warnings, 'conflict_keys': conflict_keys},
        'diff': _diff_view(revision, base),
        'events': [_event_summary(event) for event in events],
        'validity': {'valid': dependency.get('valid', False), 'reasons': dependency.get('reasons') or []},
        'publish_blockers': blockers,
        'can_publish': not blockers,
        'active_index_id': active_index_id,
        'active_revision_id': topic.active_revision_id,
        'history': [_revision_summary(item) for item in revisions],
    }


async def _topic_view(session, topic: WikiTopic, *, active_index, day, include_revisions: bool = True) -> dict:
    revisions = await wiki_repo.revisions_for_topic(session, topic.id)
    latest = revisions[0] if revisions else None
    active = await wiki_repo.get_revision(session, topic.active_revision_id) if topic.active_revision_id else None
    dependency = {'valid': False, 'reasons': []}
    if active is not None:
        dependency = await validate_revision_dependencies(session, active, topic, index=active_index, day=day)
        if active.status != 'published':
            dependency = {'valid': False, 'reasons': sorted(set(dependency['reasons'] + [f'WIKI_REVISION_{active.status.upper()}']))}
    else:
        reasons = []
        if latest is not None:
            if latest.status == 'blocked':
                reasons = [item['code'] for item in _validation_from_body(latest)[0]]
            elif latest.status in {'stale', 'withdrawn'}:
                reasons = [f'WIKI_REVISION_{latest.status.upper()}']
            else:
                reasons = ['WIKI_NOT_PUBLISHED']
        else:
            reasons = ['WIKI_NOT_COMPILED']
        dependency = {'valid': False, 'reasons': sorted(set(reasons))}
    events = await wiki_repo.list_events(session, topic_id=topic.id, limit=50)
    review_types = {'published', 'reactivated', 'rolled_back', 'withdrawn', 'compile_blocked', 'compile_rejected'}
    review_events = [event for event in events if event.event_type in review_types]
    last_review = review_events[0].created_at if review_events else (latest.created_at if latest else None)
    selected = active or latest
    conflicts = sorted(_conflict_keys_from_body(selected)) if selected else []
    status = active.status if active is not None else (latest.status if latest is not None else 'pending')
    unclassified = []
    if active_index is not None:
        try:
            unclassified = await unclassified_source_families(
                session, index=active_index, domain=topic.domain,
                selector=topic.selector_json or {}, day=day)
        except ApplicationError:
            unclassified = []
    pending = [] if dependency.get('valid') else list(dependency.get('reasons') or [])
    if unclassified:
        pending.append('WIKI_UNCLASSIFIED_SOURCES')
    view = {
        'id': topic.id, 'domain': topic.domain, 'topic_key': topic.topic_key, 'scope': topic.scope,
        'selector': topic.selector_json, 'active_revision_id': topic.active_revision_id,
        'active_revision_no': active.revision_no if active else None,
        'latest_revision_id': latest.id if latest else None,
        'latest_revision_no': latest.revision_no if latest else None,
        'latest_status': latest.status if latest else None,
        'status': status,
        'title': selected.title if selected else None,
        'source_count': (selected.input_manifest_json or {}).get('document_count', 0) if selected else 0,
        'source_families': list((topic.selector_json or {}).get('source_families') or []),
        'revision_count': len(revisions),
        'unresolved_conflicts': len(conflicts),
        'conflict_keys': conflicts,
        'versions': [_revision_summary(item) for item in revisions] if include_revisions else [],
        'last_review_at': last_review,
        'validity': {'valid': dependency.get('valid', False), 'reasons': dependency.get('reasons') or []},
        'pending_reasons': list(dict.fromkeys(pending)),
        'unclassified_source_families': unclassified,
        'created_at': topic.created_at, 'updated_at': topic.updated_at, 'lock_version': topic.lock_version,
    }
    return view


class WikiAdminService:
    def __init__(self, database, *, clock=business_date):
        self.db = database
        self.clock = clock

    async def create_topic(self, identity, request: WikiTopicCreate) -> dict:
        async with self.db.sessions.begin() as session:
            await admin_actor(session, identity)
            existing = await wiki_repo.get_topic_by_key(session, request.domain, 'public', request.topic_key)
            if existing is not None:
                raise fail('WIKI_TOPIC_EXISTS', '同一领域下主题键已存在。')
            selector = canonical_selector(request.domain, request.selector.model_dump())
            topic = await wiki_repo.create_topic(session, domain=request.domain, topic_key=request.topic_key,
                                                 selector=selector)
            await wiki_repo.add_event(session, topic_id=topic.id, revision_id=None,
                                      actor_id=identity.subject_id, event_type='topic_created',
                                      reason_code=None, request_id=None,
                                      payload={'domain': request.domain, 'topic_key': request.topic_key,
                                               'source_families': selector['source_families'],
                                               'topic_terms': selector['topic_terms']})
            active_index = await wiki_repo.active_index(session)
            return await _topic_view(session, topic, active_index=active_index, day=self.clock())

    async def list_topics(self, identity, *, status: str | None = None, domain: str | None = None,
                          limit: int = 20, offset: int = 0) -> dict:
        async with self.db.sessions() as session:
            await admin_actor(session, identity)
            active_index = await wiki_repo.active_index(session)
            topics = await wiki_repo.list_topics(session, domain=domain)
            views = []
            for topic in topics:
                view = await _topic_view(session, topic, active_index=active_index, day=self.clock())
                if status and view['status'] != status:
                    continue
                views.append(view)
            total = len(views)
            page = views[offset:offset + limit]
            return {'topics': page, 'total': total, 'has_more': offset + len(page) < total, 'offset': offset,
                    'active_index_id': active_index.id if active_index else None}

    async def revision_detail(self, identity, revision_id: str) -> dict:
        async with self.db.sessions() as session:
            await admin_actor(session, identity)
            revision = await wiki_repo.get_revision(session, revision_id)
            if revision is None:
                raise fail('WIKI_REVISION_NOT_FOUND', '未找到主题页版本。', 404)
            topic = await wiki_repo.get_topic(session, revision.topic_id)
            if topic is None:
                raise fail('WIKI_TOPIC_NOT_FOUND', '未找到主题页。', 404)
            active_index = await wiki_repo.active_index(session)
            return await _revision_detail(session, revision, topic, active_index=active_index, day=self.clock())

    async def create_manual_revision(self, identity, topic_id: str, request: WikiManualRevisionRequest) -> dict:
        async with self.db.sessions.begin() as session:
            await admin_actor(session, identity)
            await publication_lock(self.db, session)
            topic = await wiki_repo.get_topic(session, topic_id, lock=True)
            if topic is None:
                raise fail('WIKI_TOPIC_NOT_FOUND', '未找到主题页。', 404)
            request_hash = stable_digest({'action': 'manual_revision', **request.model_dump(mode='json')})
            existing = await wiki_repo.find_manual_request(session, topic_id, request.client_request_id)
            if existing is not None:
                if existing.request_hash != request_hash:
                    raise fail('WIKI_IDEMPOTENCY_CONFLICT', '同一请求编号不能更换修订内容。')
                active_index = await wiki_repo.active_index(session)
                return await _revision_detail(session, existing, topic, active_index=active_index, day=self.clock())
            base = await wiki_repo.get_revision(session, request.base_revision_id, lock=True)
            if base is None or base.topic_id != topic_id:
                raise fail('WIKI_BASE_REVISION_INVALID', '指定基础版本不属于当前主题页。')
            active_index = await wiki_repo.active_index(session)
            if active_index is None:
                raise fail('ACTIVE_VECTOR_INDEX_MISSING', '没有活动向量索引，不能创建人工修订。')
            selector = topic_selector(topic)
            snapshot = await build_public_input_snapshot(session, index=active_index, domain=topic.domain,
                                                         selector=selector, day=self.clock())
            if not snapshot['manifest']['documents']:
                raise fail('WIKI_INPUT_EMPTY', '选材范围内没有当前有效的公开原文。')
            known = await self._known_topics(session, topic.domain)
            content = {
                'title': request.title, 'aliases': list(request.aliases),
                'claims': [claim.model_dump(mode='json') for claim in request.claims],
                'related_topics': list(request.related_topics),
                'open_questions': list(request.open_questions),
            }
            result = validate_content(snapshot, content, topic_key=topic.topic_key,
                                      selector_terms=list(selector['topic_terms']), known_topics=known)
            revision_no = await wiki_repo.next_revision_no(session, topic_id)
            revision = WikiRevision(
                id=uuid4().hex, topic_id=topic_id, revision_no=revision_no,
                base_revision_id=base.id, base_revision_key=f'manual:{request.client_request_id}',
                revision_kind='manual', index_id=active_index.id,
                input_hash=snapshot['input_hash'], compiler_hash=stable_digest({'protocol': 'wiki-manual-v1'}),
                content_hash=result['content_hash'], title=result['normalized']['title'],
                body_json={
                    'topic_key': topic.topic_key, 'domain': topic.domain,
                    'title': result['normalized']['title'], 'aliases': result['normalized']['aliases'],
                    'claims': result['normalized']['claims'],
                    'related_topics': result['normalized']['related_topics'],
                    'open_questions': result['normalized']['open_questions'],
                    'validation': {'errors': result['errors'], 'warnings': result['warnings'],
                                   'conflict_keys': result['conflict_keys']},
                    'compiler': {'protocol': 'wiki-manual-v1', 'base_revision_id': base.id},
                },
                input_manifest_json=snapshot['manifest'], status=result['status'], job_id=None,
                manual_request_id=request.client_request_id, request_hash=request_hash,
                review_note=request.note, created_by=identity.subject_id, created_at=utcnow(),
                published_at=None,
            )
            terms = result['terms'] if result['status'] == 'in_review' else []
            links = await self._links_for(session, topic, result['normalized']['related_topics'],
                                          enabled=result['status'] == 'in_review')
            claims_rows = result['normalized']['claims']
            evidence_by_claim = [
                [{key: ev[key] for key in ['chunk_id', 'document_id', 'document_version',
                                           'document_fingerprint', 'chunk_hash', 'quote',
                                           'start_offset', 'end_offset', 'locator_json']}
                 for ev in claim['evidence']]
                for claim in claims_rows
            ]
            await wiki_repo.add_revision_graph(session, revision, claims=claims_rows,
                                               evidence_by_claim=evidence_by_claim, terms=terms, links=links)
            error_codes = [item['code'] for item in result['errors']]
            await wiki_repo.add_event(
                session, topic_id=topic_id, revision_id=revision.id, actor_id=identity.subject_id,
                event_type='manual_revision_created',
                reason_code='VALIDATED' if result['status'] == 'in_review' else (error_codes[0] if error_codes else 'WIKI_BLOCKED'),
                request_id=request.client_request_id,
                payload={'revision_id': revision.id, 'revision_no': revision_no,
                         'status': result['status'], 'base_revision_id': base.id,
                         'errors': error_codes})
            topic.updated_at = utcnow()
            topic.lock_version += 1
            await session.flush()
            return await _revision_detail(session, revision, topic, active_index=active_index, day=self.clock())

    async def publish(self, identity, revision_id: str, request: WikiPublishRequest) -> dict:
        async with self.db.sessions.begin() as session:
            await admin_actor(session, identity)
            await publication_lock(self.db, session)
            initial = await wiki_repo.get_revision(session, revision_id)
            if initial is None:
                raise fail('WIKI_REVISION_NOT_FOUND', '未找到主题页版本。', 404)
            topic = await wiki_repo.get_topic(session, initial.topic_id, lock=True)
            if topic is None:
                raise fail('WIKI_TOPIC_NOT_FOUND', '未找到主题页。', 404)
            revision = await wiki_repo.get_revision(session, revision_id, lock=True)
            request_hash = stable_digest({
                'action': 'publish', 'revision_id': revision_id,
                'expected_active_revision_id': request.expected_active_revision_id,
                'expected_index_id': request.expected_index_id, 'review_note': request.review_note,
            })
            existing_event = await self._request_event(session, topic.id, request.client_request_id,
                                                       {'published', 'reactivated', 'rolled_back', 'withdrawn'})
            if existing_event is not None:
                if (existing_event.payload or {}).get('request_hash') != request_hash:
                    raise fail('WIKI_IDEMPOTENCY_CONFLICT', '同一请求编号不能更换发布参数。')
                return (existing_event.payload or {}).get('receipt') or {}
            if topic.active_revision_id != request.expected_active_revision_id:
                raise fail('WIKI_ACTIVE_REVISION_CHANGED', '主题页活动版本已变化，请刷新后重试。')
            active_index = await wiki_repo.active_index(session)
            if active_index is None:
                raise fail('ACTIVE_VECTOR_INDEX_MISSING', '没有活动向量索引，不能发布主题页。')
            if active_index.id != request.expected_index_id:
                raise fail('WIKI_INDEX_CHANGED', '活动索引已切换，请刷新后重试。')
            if revision.index_id != active_index.id:
                raise fail('WIKI_INDEX_CHANGED', '该版本基于旧索引编译，请重新构建主题页。')
            if revision.status == 'in_review':
                event_type = 'published'
            elif revision.status in {'published', 'superseded'}:
                if topic.active_revision_id == revision.id and revision.status == 'published':
                    raise fail('WIKI_ALREADY_ACTIVE', '该版本已是当前活动版本。')
                event_type = 'rolled_back'
            elif revision.status == 'blocked':
                raise fail('WIKI_REVISION_BLOCKED', '校验失败或存在冲突的版本不能发布。')
            elif revision.status == 'withdrawn':
                raise fail('WIKI_REVISION_WITHDRAWN', '已撤回版本不能重新激活，请重新编译或创建修订。')
            elif revision.status == 'stale':
                raise fail('WIKI_REVISION_STALE', '版本已过期，请重新编译。')
            else:
                raise fail('WIKI_REVISION_NOT_VALIDATED', '该版本尚未通过校验，不能发布。')
            if _conflict_keys_from_body(revision):
                raise fail('WIKI_CONFLICT_UNRESOLVED', '存在未解决冲突，不能发布。')
            await self._verify_rows_match_body(session, revision)
            dependency = await validate_revision_dependencies(session, revision, topic, index=active_index,
                                                              day=self.clock())
            if not dependency['valid']:
                raise _error_from_reasons(dependency['reasons'])
            previous = await wiki_repo.get_revision(session, topic.active_revision_id) if topic.active_revision_id else None
            if previous is not None and previous.id != revision.id and previous.status == 'published':
                previous.status = 'superseded'
            revision.status = 'published'
            revision.published_at = utcnow()
            if request.review_note:
                revision.review_note = request.review_note
            topic.active_revision_id = revision.id
            topic.updated_at = utcnow()
            topic.lock_version += 1
            receipt = {
                'topic_id': topic.id, 'revision_id': revision.id, 'revision_no': revision.revision_no,
                'status': 'published', 'active_revision_id': revision.id,
                'previous_active_revision_id': request.expected_active_revision_id,
                'index_id': active_index.id, 'content_hash': revision.content_hash,
                'input_hash': revision.input_hash, 'published_at': revision.published_at.isoformat(),
                'review_note': revision.review_note,
            }
            await wiki_repo.add_event(
                session, topic_id=topic.id, revision_id=revision.id, actor_id=identity.subject_id,
                event_type=event_type, reason_code='ROLLBACK' if event_type == 'rolled_back' else 'REVIEW_APPROVED',
                request_id=request.client_request_id,
                payload={'request_hash': request_hash, 'receipt': receipt, 'review_note': request.review_note})
            return receipt

    async def withdraw(self, identity, topic_id: str, request: WikiWithdrawRequest) -> dict:
        async with self.db.sessions.begin() as session:
            await admin_actor(session, identity)
            await publication_lock(self.db, session)
            topic = await wiki_repo.get_topic(session, topic_id, lock=True)
            if topic is None:
                raise fail('WIKI_TOPIC_NOT_FOUND', '未找到主题页。', 404)
            request_hash = stable_digest({
                'action': 'withdraw', 'topic_id': topic_id,
                'expected_active_revision_id': request.expected_active_revision_id,
                'reason': request.reason, 'reason_code': request.reason_code,
            })
            existing_event = await self._request_event(session, topic_id, request.client_request_id,
                                                       {'published', 'reactivated', 'rolled_back', 'withdrawn'})
            if existing_event is not None:
                if (existing_event.payload or {}).get('request_hash') != request_hash:
                    raise fail('WIKI_IDEMPOTENCY_CONFLICT', '同一请求编号不能更换撤回参数。')
                return (existing_event.payload or {}).get('receipt') or {}
            if topic.active_revision_id != request.expected_active_revision_id:
                raise fail('WIKI_ACTIVE_REVISION_CHANGED', '主题页活动版本已变化，请刷新后重试。')
            revision = await wiki_repo.get_revision(session, topic.active_revision_id, lock=True)
            if revision is None:
                raise fail('WIKI_REVISION_NOT_FOUND', '未找到活动版本。', 404)
            if revision.status not in {'published', 'stale'}:
                raise fail('WIKI_NOT_PUBLISHED', '只有当前活动版本可以撤回。')
            revision.status = 'withdrawn'
            topic.active_revision_id = None
            topic.updated_at = utcnow()
            topic.lock_version += 1
            receipt = {
                'topic_id': topic.id, 'revision_id': revision.id, 'revision_no': revision.revision_no,
                'status': 'withdrawn', 'active_revision_id': None,
                'previous_active_revision_id': revision.id, 'reason_code': request.reason_code,
                'withdrawn_at': utcnow().isoformat(),
            }
            await wiki_repo.add_event(
                session, topic_id=topic.id, revision_id=revision.id, actor_id=identity.subject_id,
                event_type='withdrawn', reason_code=request.reason_code,
                request_id=request.client_request_id,
                payload={'request_hash': request_hash, 'receipt': receipt, 'reason': request.reason})
            return receipt

    async def _known_topics(self, session, domain: str) -> dict[str, str]:
        rows = (await session.scalars(select(WikiTopic).where(
            WikiTopic.domain == domain, WikiTopic.scope == 'public'))).all()
        return {row.topic_key: row.id for row in rows}

    async def _links_for(self, session, topic: WikiTopic, related: list[str], *, enabled: bool) -> list[dict]:
        if not enabled or not related:
            return []
        rows = (await session.scalars(select(WikiTopic).where(
            WikiTopic.domain == topic.domain, WikiTopic.scope == 'public',
            WikiTopic.topic_key.in_(related)))).all()
        by_key = {row.topic_key: row.id for row in rows}
        return [{'target_topic_id': by_key[key], 'relation': 'related'}
                for key in related if key in by_key and key != topic.topic_key]

    async def _request_event(self, session, topic_id: str, request_id: str, event_types: set[str]):
        from smart_cs.db.models import WikiEvent
        return await session.scalar(select(WikiEvent).where(
            WikiEvent.topic_id == topic_id, WikiEvent.request_id == request_id,
            WikiEvent.event_type.in_(sorted(event_types))).order_by(WikiEvent.created_at).limit(1))

    async def _verify_rows_match_body(self, session, revision: WikiRevision) -> None:
        graph = await wiki_repo.revision_graph(session, revision.id)
        body_claims = (revision.body_json or {}).get('claims') or []
        if len(graph['claims']) != len(body_claims):
            raise fail('WIKI_CONTENT_HASH_MISMATCH', '草稿断言记录与正文不一致。')
        evidence_by_claim: dict[str, list] = {}
        for row in graph['evidence']:
            evidence_by_claim.setdefault(row.claim_id, []).append(row)
        body_by_key = {claim.get('key'): claim for claim in body_claims}
        for claim in graph['claims']:
            raw = body_by_key.get(claim.claim_key)
            if raw is None or raw.get('statement') != claim.statement \
                    or list(raw.get('conditions') or []) != list(claim.conditions_json or []) \
                    or list(raw.get('exceptions') or []) != list(claim.exceptions_json or []):
                raise fail('WIKI_CONTENT_HASH_MISMATCH', '草稿断言记录与正文不一致。')
            raw_ev = sorted([(ev.get('chunk_id'), ev.get('document_id'), ev.get('quote'),
                              ev.get('start_offset'), ev.get('end_offset'), ev.get('chunk_hash'),
                              ev.get('document_version'), ev.get('document_fingerprint'))
                             for ev in raw.get('evidence') or []])
            row_ev = sorted([(row.chunk_id, row.document_id, row.quote, row.start_offset, row.end_offset,
                              row.chunk_hash, row.document_version, row.document_fingerprint)
                             for row in evidence_by_claim.get(claim.id, [])])
            if raw_ev != row_ev:
                raise fail('WIKI_CONTENT_HASH_MISMATCH', '草稿引文记录与正文不一致。')
