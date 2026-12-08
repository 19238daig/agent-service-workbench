"""Verify normal chunk ingestion, pgvector, auth and citations in disposable schemas."""
import argparse
import asyncio
from contextlib import ExitStack
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import secrets
from time import perf_counter
from unittest.mock import patch
from urllib.parse import urlparse

from dotenv import load_dotenv
import httpx
from sqlalchemy import select, update

import quality_database
from evaluate_chunking import corpus_sources, normalized, score, summarize
from evaluate_hybrid import write
from smart_cs.db.database import configured_database
from smart_cs.db.models import AuthCredential, KnowledgeChunk, KnowledgeDocument, RetrievalIndex, User
from smart_cs.evaluation.formal_quality import local_folder
from smart_cs.evaluation.rag_assessment import RagRelease, hit_groups, rag_freeze_state, score_ranking
from smart_cs.ingestion.parsers import parse
from smart_cs.ingestion.pipeline import IngestionError, IngestionPipeline
from smart_cs.ingestion.preparation import normalize
from smart_cs.models import build_agent_models, model_credentials_configured
from smart_cs.observability.context import RunObservation, run_context
from smart_cs.retrieval.dense import DenseRetriever
from smart_cs.retrieval.grounding import GroundedAnswerService, policy_fingerprint
from smart_cs.retrieval.indexes import DenseIndexBuilder
from smart_cs.retrieval.policy import business_date
from smart_cs.retrieval.reranking import CrossEncoderReranker
from smart_cs.schemas.identity import IdentityContext
from smart_cs.services.auth import hash_password
from smart_cs.settings import ENV_PATH, PROJECT_ROOT

RELEASE = 'public-after-sales-v3'
OUTPUT = PROJECT_ROOT / '.local/chunking'
ROUND2 = PROJECT_ROOT / 'tests/fixtures/chunking_public_round2.json'
MODES = {'baseline': 'structural', 'candidate': 'article-merge'}
ANSWER_CASES = {'return-gift', 'unclaimed-parcel', 'complaint-timing', 'platform-exit'}
UNSUPPORTED = '请从政策资料中查出我本人订单 ZZX-8831 的实际付款金额和退款到账日期。'


def require(condition, reason):
    if not condition:
        raise AssertionError(reason)


async def active_index_id(db):
    async with db.sessions() as session:
        return await session.scalar(select(RetrievalIndex.id).where(RetrievalIndex.active.is_(True)))


async def login(client, name, password):
    response = await client.post('/api/auth/login', json={'login_name': name, 'password': password})
    require(response.status_code == 200, 'fixture_login')
    return {'Authorization': 'Bearer ' + response.json()['access_token']}


async def seed_identity(db, password):
    async with db.sessions.begin() as session:
        for role, name in [('customer', 'chunk-alice'), ('customer', 'chunk-bob'), ('admin', 'chunk-admin')]:
            session.add(User(id=name, role=role, display_name=name))
            await session.flush()
            session.add(AuthCredential(user_id=name, login_name=name, password_hash=hash_password(password), enabled=True))


async def ingest_public(db, root, mode, sources, *, same_version=False):
    target = root / 'data' / RELEASE
    target.mkdir(parents=True)
    source_manifest = PROJECT_ROOT / 'data' / RELEASE / 'source_manifest.json'
    (target / 'source_manifest.json').write_bytes(source_manifest.read_bytes())
    pipeline = IngestionPipeline(db, root=root)
    receipts = []
    for path, spec, _ in sources:
        selected = spec if same_version or mode == 'structural' else {**spec, 'version': spec['version'][:28] + '-am1'}
        record = await pipeline.ingest(path, selected, {'chunker': mode}, publish=True)
        receipts.append(record)
    repeated = await pipeline.ingest(path, selected, {'chunker': mode}, publish=True)
    require(repeated['unchanged'] and repeated['document_id'] == record['document_id'], 'unexpected_duplicate_ingest')
    # Observe the production guard on publishing new versions of an identical artifact.
    replacement = {**selected, 'version': 'trial-replacement'}
    try:
        await pipeline.ingest(path, replacement, {'chunker': mode}, publish=True)
    except IngestionError as error:
        require(error.code == 'ARTIFACT_ALREADY_PUBLISHED', 'unexpected_publication_guard')
    else:
        raise AssertionError('publication_guard_missing')
    return pipeline, receipts


async def control_documents(db, root, pipeline, mode):
    controls = {}
    for name, scope, owner in [('private', 'private', 'chunk-alice'), ('expired', 'public', None)]:
        path = root / f'{name}-control.md'
        canary = f'SEGMENT-{name.upper()}-1082'
        path.write_text(f'# {canary}\n第一段保留受控测试文字。\n\n第二段保留独立测试条件。', 'utf-8')
        spec = {'source_key': 'chunk-control-' + name, 'title': canary, 'version': 'v1',
                'domain': 'helpdesk_reference', 'access_scope': scope, 'owner_id': owner,
                'effective_from': '2020-01-01', 'source_type': 'operator_document',
                'publisher': 'Isolated verification fixture', 'license': 'internal-test'}
        control = await pipeline.ingest(path, spec, {'chunker': mode}, publish=True)
        controls[name] = (control['document_id'], canary)
    async with db.sessions.begin() as session:
        await session.execute(update(KnowledgeDocument).where(
            KnowledgeDocument.id == controls['expired'][0]).values(effective_until='2021-01-01'))
    return controls


async def verify_merged_source(db, sources, receipts):
    parsed = {receipt['document_id']: [normalize(block.text) for block in parse(path)]
              for (path, _, _), receipt in zip(sources, receipts, strict=True)}
    count, segment_count = 0, 0
    async with db.sessions() as session:
        chunks = (await session.scalars(select(KnowledgeChunk).where(KnowledgeChunk.document_id.in_(parsed)))).all()
    for chunk in chunks:
        segments = chunk.locator.get('segments', [])
        if not segments:
            continue
        selected = []
        require(chunk.locator['block_indices'] == [x['block_index'] for x in segments], 'block_indices_differ')
        end = 0
        for segment in segments:
            raw = parsed[chunk.document_id][segment['block_index']]
            segment_text = raw[segment['char_start']:segment['char_end']]
            start = segment['chunk_start']
            require(start == (end + 1 if selected else 0), 'chunk_segment_gap')
            end = segment['chunk_end']
            require(chunk.content[start:end] == segment_text, 'chunk_segment_differs_from_source')
            selected.append(segment_text)
        require(chunk.content == '\n'.join(selected), 'chunk_not_reconstructible')
        require(sha256(chunk.content.encode()).hexdigest() == chunk.content_hash, 'chunk_hash_invalid')
        count += 1
        segment_count += len(segments)
    return {'merged_chunks_verified': count, 'mapped_segments_verified': segment_count}


async def search(client, headers, query, *, collections=None):
    payload = {'query': query, 'top_k': 20, 'mode': 'dense'}
    if collections:
        payload['collections'] = collections
    response = await client.post('/api/knowledge/search', json=payload, headers=headers)
    require(response.status_code == 200, f'search_http_{response.status_code}')
    return response.json()['documents']


def ids(documents):
    return {doc['metadata']['document_id'] for doc in documents}


async def verify_acl(client, accounts, controls):
    owner, outsider, admin = accounts
    doc_id, token = controls['private']
    hits = await search(client, owner, token)
    require(doc_id in ids(hits), 'owner_cannot_retrieve_private')
    hit = next(d for d in hits if d['metadata']['document_id'] == doc_id)
    block_path = f"/api/knowledge/documents/{doc_id}/chunks/{hit['id']}"
    file_path = f'/api/knowledge/documents/{doc_id}/file'
    for path in [block_path, file_path]:
        require((await client.get(path, headers=owner)).status_code == 200, 'owner_read_denied')
        for account in [outsider, admin]:
            require((await client.get(path, headers=account)).status_code == 404, 'private_content_exposed')
    for account in [outsider, admin]:
        require(doc_id not in ids(await search(client, account, token)), 'private_retrieval_exposed')
    expired_id, expired_token = controls['expired']
    expired_hits = await search(client, owner, expired_token, collections=['helpdesk_reference'])
    require(expired_id not in ids(expired_hits), 'expired_policy_retrieved')
    require((await client.post('/api/knowledge/search', json={'query': token})).status_code == 401,
            'unauthenticated_knowledge_access')
    return {'owner_only': True, 'expired_excluded': True, 'login_required': True}


def as_score_rows(documents):
    return [{'id': row['id'], 'content': row['content'], 'heading': row['metadata']['heading'],
             'source': Path(row['source']).stem} for row in documents]


async def run_answer(question, documents, engine, retriever, identity, client, headers):
    answer = await engine.answer(question, documents)
    if answer['status'] != 'answered':
        return {'status': answer['status'], 'reason': answer['reason_code'], 'answer': answer['answer']}
    citations = answer['citations']
    require(bool(citations), 'uncited_answer')
    await retriever.revalidate_citations(citations, identity)
    for cite in citations:
        block = await client.get(cite['block_url'], headers=headers)
        require(block.status_code == 200, 'citation_block_http_failed')
        item = block.json()
        require(item['locator'] == cite['locator'] and item['chunk_sha256'] == cite['chunk_sha256']
                and item['version'] == cite['version'] and item['artifact_sha256'] == cite['artifact_sha256'],
                'citation_locator_mismatch')
        file = await client.get(item['file_url'].split('#')[0], headers=headers)
        require(file.status_code == 200 and sha256(file.content).hexdigest() == cite['artifact_sha256'],
                'citation_original_mismatch')
    return {'status': answer['status'], 'reason': answer['reason_code'], 'answer': answer['answer'],
            'citations': citations, 'claims': answer['claims'], 'original_files_verified': len(citations)}


def trace_context(case, documents):
    return [{'id': item['id'], 'source': Path(item['source']).stem,
             'version': item['metadata']['version'], 'locator': item['metadata'].get('locator'),
             'artifact_sha256': item['metadata']['artifact_sha256'],
             'groups': sorted(hit_groups(case, item)), 'characters': len(item['content'])} for item in documents]


async def assess_rag_cases(client, owner, identity, retriever, reranker, engine, probes, arm, root, index, budget):
    rows = []
    for case in probes:
        row = {'case': case.id, 'arm': arm}
        started = perf_counter()
        try:
            response = await client.post('/api/knowledge/search', headers=owner, json={
                'query': case.question, 'top_k': 20, 'mode': 'dense', 'collections': ['consumer_reference']})
            require(response.status_code == 200, f'search_http_{response.status_code}')
            body = response.json()
            require(body['index_id'] == index and body['as_of'] == business_date().isoformat(), 'assessment_index_or_date')
            hits = body['documents']
            retrieved = perf_counter()
            row['dense_at_20'] = score_ranking(case, hits, 20)
            ranked = await reranker.rank(case.question, hits, revalidate=lambda docs: retriever.revalidate(docs, identity))
            selected = ranked['documents']
            row.update(rerank_at_5=score_ranking(case, ranked['ranked_candidates'], 5),
                       model_context=score_ranking(case, selected, reranker.config.context_k),
                       retrieved=trace_context(case, hits), ranked=trace_context(case, ranked['ranked_candidates'][:5]),
                       context=trace_context(case, selected), reranker_calls=ranked['audit']['model_calls'],
                       retrieval_ms=round((retrieved-started)*1000, 1), rerank_ms=round((perf_counter()-retrieved)*1000, 1))
            if engine:
                budget.start_case()
                before_answer = perf_counter()
                observation = RunObservation(case.id, case.id, case.id)
                token = run_context.set(observation)
                try:
                    row['answer'] = await run_answer(case.question, selected, engine, retriever, identity, client, owner)
                finally:
                    run_context.reset(token)
                    row['calls'] = observation.calls
                    row['answer_ms'] = round((perf_counter()-before_answer)*1000, 1)
        except Exception as error:
            row['error'] = getattr(error, 'code', None) or (str(error) if isinstance(error, AssertionError) else type(error).__name__)
        row['total_ms'] = round((perf_counter()-started)*1000, 1)
        rows.append(row)
        write(root / 'cases.json', rows)
    return rows


async def verify_arm(db, root, name, probes, sources, knowledge_model, *, assessment=False, budget=None):
    from smart_cs.api import main as api
    mode = MODES[name]
    pipeline, receipts = await ingest_public(db, root, mode, sources, same_version=assessment)
    archive = await verify_merged_source(db, sources, receipts)
    count = sum(r['chunks'] for r in receipts)
    require(count == (522 if name == 'candidate' else 1115), 'benchmark_chunk_count_drift')
    require((archive['merged_chunks_verified'] > 0) == (name == 'candidate'), 'unexpected_merged_locator_count')
    password = secrets.token_urlsafe(24)
    await seed_identity(db, password)
    controls = await control_documents(db, root, pipeline, mode)
    builder = DenseIndexBuilder(db, root=root)
    index = await builder.build(public_corpus=RELEASE)
    require(not index['active'] and await active_index_id(db) is None, 'candidate_staging_switched_index')
    await builder.activate(index['index_id'], expected_active=None)
    write(root / 'index.json', index)
    write(root / 'structure.json', {'public_chunks': count, **archive, 'fresh_version': name == 'candidate',
                                  'publication_guard_observed': True})
    identity = IdentityContext(subject_id='chunk-alice', authenticated=True, mode='authenticated_session')
    retriever = DenseRetriever(db)
    reranker = CrossEncoderReranker()
    engine = GroundedAnswerService(knowledge_model, revalidate=lambda docs: retriever.revalidate(docs, identity)) if knowledge_model else None
    with patch.object(api, 'database', db), patch.object(api, 'PROJECT_ROOT', root), \
            patch.object(api.app.state, 'database', db, create=True):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=api.app), base_url='http://localhost') as client:
            accounts = [await login(client, account, password) for account in ('chunk-alice','chunk-bob','chunk-admin')]
            owner = accounts[0]
            acl = await verify_acl(client, accounts, controls)
            write(root / 'access.json', acl)
            if assessment:
                rows = await assess_rag_cases(client, owner, identity, retriever, reranker, engine, probes, name, root,
                                              index['index_id'], budget)
                return {'public_chunks': count, 'index_id': index['index_id'], 'assigned': len(probes),
                        'completed': sum('error' not in item for item in rows), **archive, **acl}
            rows = []
            for case in probes:
                hits = await search(client, owner, case['question'], collections=['consumer_reference'])
                reranked = (await reranker.rank(case['question'], hits,
                            revalidate=lambda docs: retriever.revalidate(docs, identity)))['documents']
                result = {'case': case['id'], 'dense_at_20': score(case, as_score_rows(hits)),
                          'rerank_at_5': score(case, as_score_rows(reranked))}
                if case['id'] in ANSWER_CASES:
                    result['answer'] = await run_answer(case['question'], reranked, engine, retriever, identity, client, owner)
                rows.append(result)
                write(root / 'cases.json', rows)
            hits = await search(client, owner, UNSUPPORTED, collections=['consumer_reference'])
            ranked = (await reranker.rank(UNSUPPORTED, hits,
                      revalidate=lambda docs: retriever.revalidate(docs, identity)))['documents']
            unsupported = await run_answer(UNSUPPORTED, ranked, engine, retriever, identity, client, owner)
    return {'public_chunks': count, 'index_id': index['index_id'], 'probes': len(rows),
            **archive, **acl, 'dense_at_20': summarize(rows, 'dense_at_20'),
            'rerank_at_5': summarize(rows, 'rerank_at_5'),
            'answer_cases': {row['case']: row['answer']['status'] for row in rows if 'answer' in row},
            'answers_with_originals': sum(bool(row.get('answer', {}).get('original_files_verified')) for row in rows),
            'unsupported_answer': unsupported['status'], 'unsupported_reason': unsupported['reason'],
            'released_answer_review': 'Model support check plus literal citation validation. Independent answer review pending.'}


async def verify(root, args):
    url = urlparse(os.environ.get('DATABASE_URL', ''))
    require(url.scheme == 'postgresql+asyncpg' and url.hostname in {'localhost','127.0.0.1','::1'}, 'loopback_postgresql_required')
    generation = not args.assessment_release or args.answers
    if generation:
        require(model_credentials_configured(), 'configured_chat_models_required')
    model = build_agent_models()['knowledge_rag'] if generation else None
    sources = corpus_sources()
    probes = json.loads(ROUND2.read_text('utf-8')) if not args.assessment_release else ()
    first_probes = json.loads((PROJECT_ROOT/'tests/fixtures/chunking_public_probes.json').read_text('utf-8'))
    prior = {(row['source'], row['article']) for row in first_probes}
    require(not prior.intersection((row['source'], row['article']) for row in probes), 'round2_clause_overlap')
    manifest = {'probes_sha256': sha256(ROUND2.read_bytes()).hexdigest(),
                                  'sources': {p.name: fingerprint for p, _, fingerprint in sources},
                                  'answer_cases': sorted(ANSWER_CASES), 'chat_model': model.model_name if model else None,
                                  'scope': 'local disposable PostgreSQL schemas, authenticated ASGI API',
                                  'source_clause_overlap': 0, 'independent_review': 'pending'}
    budget = None
    if args.assessment_release:
        folder = local_folder(OUTPUT / 'releases', args.assessment_release)
        release = RagRelease.model_validate_json((folder / 'release.json').read_text('utf-8'))
        require(release.source_hashes == manifest['sources'], 'assessment_corpus_changed')
        pending, freeze = rag_freeze_state(folder, release)
        if args.formal:
            require(not pending and (folder / 'freeze.json').exists()
                    and json.loads((folder / 'freeze.json').read_text('utf-8')) == freeze, 'rag_release_unverified')
        probes = tuple(case for case in release.cases if not args.case_id or case.id in args.case_id)
        require(probes and (not args.case_id or {case.id for case in probes} == set(args.case_id)), 'unknown_rag_case')
        manifest.update(assessment=True, cases=[case.model_dump(mode='json') for case in probes], answers=generation,
                        release=args.assessment_release, release_sha256=freeze['release_sha256'],
                        release_binding=freeze if args.formal else None, answer_policy_sha256=policy_fingerprint(),
                        labels_pending=len(pending), formal=args.formal, business_date=business_date().isoformat(),
                        candidate_k=20, ranking_k=5, reranker=CrossEncoderReranker().config.model_dump(),
                        answer_cases=[case.id for case in probes] if generation else [],
                        fee_scope='embedding and reranking use local unbilled services')
    write(root / 'manifest.json', manifest)
    live = configured_database()
    result = {}
    with ExitStack() as stack:
        if args.assessment_release and model:
            from evaluate_effectiveness import Budget
            from langchain_openai import ChatOpenAI
            budget = Budget(args.max_calls, args.max_tokens, {'calls': 0, 'tokens': 0})
            stack.enter_context(patch.object(ChatOpenAI, 'ainvoke', budget.guard(ChatOpenAI.ainvoke)))
        try:
            await run_arms(root, args, live, result, probes, sources, model, budget)
        finally:
            await live.close()


async def run_arms(root, args, live, result, probes, sources, model, budget):
    try:
        active_before = await active_index_id(live)
        for name in MODES:
            isolated = root / name
            isolated.mkdir()
            quality_database.OUT = isolated
            db = await quality_database.create(copy_public_knowledge=False)
            try:
                result[name] = await verify_arm(db, isolated, name, probes, sources, model,
                                                assessment=bool(args.assessment_release), budget=budget)
                print(json.dumps({'arm': name, 'result': result[name]}, ensure_ascii=True), flush=True)
            finally:
                try:
                    await db.close()
                finally:
                    await quality_database.cleanup()
            write(root / 'summary.json', result)
        require(await active_index_id(live) == active_before, 'workspace_active_index_changed')
        result['workspace_active_index'] = active_before
        result['isolated_schemas_cleaned'] = all((root / name / 'workflow-database-cleanup.json').is_file() for name in MODES)
        write(root / 'summary.json', result)
    finally:
        if budget:
            write(root / 'budget.json', budget.snapshot())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--run', required=True)
    parser.add_argument('--assessment-release')
    parser.add_argument('--case-id', action='append')
    parser.add_argument('--answers', action='store_true')
    parser.add_argument('--formal', action='store_true')
    parser.add_argument('--max-calls', type=int, default=60)
    parser.add_argument('--max-tokens', type=int, default=250000)
    args = parser.parse_args()
    if (args.case_id or args.answers or args.formal) and not args.assessment_release:
        parser.error('Options require --assessment-release')
    if args.formal and (args.case_id or not args.answers):
        parser.error('Formal assessment requires the complete release and answers')
    if min(args.max_calls, args.max_tokens) <= 0:
        parser.error('Budgets must be positive')
    if not re.fullmatch(r'[a-z0-9][a-z0-9-]{0,63}', args.run):
        parser.error('Invalid local run identifier')
    root = OUTPUT / args.run
    root.mkdir(parents=True, exist_ok=False)
    load_dotenv(ENV_PATH)
    try:
        with patch.dict(os.environ, {'APP_MODE': 'local_demo', 'REDIS_URL': 'memory://',
                                     'AUTH_COOKIE_SECURE': 'false', 'OTEL_EXPORTER_OTLP_ENDPOINT': ''}):
            asyncio.run(verify(root, args))
    except Exception as error:
        failure = {'error_type': type(error).__name__, 'code': getattr(error, 'code', None)}
        if isinstance(error, AssertionError):
            failure['check'] = str(error)
        write(root / 'error.json', failure)
        print(json.dumps(failure))
        return 1
    if args.assessment_release:
        summary = json.loads((root / 'summary.json').read_text('utf-8'))
        return int(any(summary[arm]['completed'] != summary[arm]['assigned'] for arm in MODES))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())

