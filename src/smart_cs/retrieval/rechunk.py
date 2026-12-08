"""Build an alternate chunk set for the currently indexed public artifacts."""
import asyncio
from hashlib import sha256

from sqlalchemy import select

from smart_cs.db.models import KnowledgeChunk, RetrievalIndex
from smart_cs.ingestion.preparation import (
    ARTICLE_CHUNKER_VERSION, CLEANER_VERSION, PARSER_VERSION, prepare_document,
)
from smart_cs.retrieval.indexes import PROTOCOL, chunk_state, digest, publication_lock
from smart_cs.schemas.errors import ApplicationError
from smart_cs.schemas.ingestion import IngestionOptions


def prepare_replacement(path, document, receipt, options):
    fingerprint = digest([document.content_hash, PARSER_VERSION, CLEANER_VERSION, options.model_dump()])
    chunk_set = f'{ARTICLE_CHUNKER_VERSION}-{fingerprint[:32]}'
    prepared = prepare_document(path, options)
    if sha256(path.read_bytes()).hexdigest() != document.content_hash or prepared['content'] != document.content:
        raise ApplicationError('SOURCE_ARTIFACT_CHANGED', '重切片结果与已发布原文不一致。', 409)
    return [
        KnowledgeChunk(
            id=f'{document.id}-am-{fingerprint[:24]}-{ordinal}', document_id=document.id,
            chunk_set=chunk_set, ordinal=ordinal,
            content=chunk['content'], content_hash=chunk['content_hash'], source_page=chunk['page'],
            heading=chunk['heading'], kind=chunk['kind'], anchor=chunk['anchor'],
            token_count=chunk['token_count'], embedding_status='pending',
            locator={**chunk['locator'], 'artifact_sha256': document.content_hash, 'source_key': receipt.source_key,
                     'version': document.version, 'page': chunk['page'], 'heading': chunk['heading'],
                     'anchor': chunk['anchor']},
        )
        for ordinal, chunk in enumerate(prepared['chunks'])
    ]


async def stage_article_index(builder, expected_active):
    """Keep the original publication and citations while staging new vectors."""
    async with builder.database.sessions() as session:
        active = await session.scalar(select(RetrievalIndex).where(RetrievalIndex.active.is_(True)))
        check_active(active, expected_active)
        config = active.configuration
        release = config.get('public_corpus')
        if not release or config.get('protocol') != PROTOCOL:
            raise ApplicationError('PUBLIC_CORPUS_REQUIRED', '活动索引需要绑定已校验的公开语料清单。', 409)
        members, _ = builder.public_release(release, config['source_manifest_hash'])
        retained = await builder.indexed_nonpublic_ids(session, active.id)
        await builder.validate_vectors(session, active)
        rows, _ = await builder.collect(session, members, retained, config.get('public_chunk_sets'))
        if digest(builder.records(rows)) != config['manifest_sha256']:
            raise ApplicationError('INDEX_CORPUS_CHANGED', '已发布资料与当前活动索引清单不一致。', 409)

    options = IngestionOptions(chunker='article-merge')
    replacements = {}
    for document, receipt, _, _ in rows:
        if document.access_scope != 'public':
            continue
        if receipt is None:
            raise ApplicationError('INGESTION_RECEIPT_REQUIRED', '公开文档缺少可核验的入库回执。', 409)
        replacements[document.id] = await asyncio.to_thread(
            prepare_replacement, builder.root / document.file_path, document, receipt, options)

    async with builder.database.sessions.begin() as session:
        await publication_lock(builder.database, session)
        builder.public_release(release, config['source_manifest_hash'])
        current_rows, current = await builder.collect(session, members, retained, config.get('public_chunk_sets'))
        check_active(current, expected_active)
        if digest(builder.records(current_rows)) != config['manifest_sha256']:
            raise ApplicationError('INDEX_CORPUS_CHANGED', '重切片期间已发布资料发生变化。', 409)
        for document_id, chunks in replacements.items():
            saved = (await session.scalars(
                select(KnowledgeChunk).where(KnowledgeChunk.document_id == document_id,
                                             KnowledgeChunk.chunk_set == chunks[0].chunk_set)
                .order_by(KnowledgeChunk.ordinal)
            )).all()
            if saved:
                if [(chunk_state(c), c.content) for c in saved] != [(chunk_state(c), c.content) for c in chunks]:
                    raise ApplicationError('INDEX_CHUNK_SET_CONFLICT', '既有候选切片内容或位置已变化。', 409)
            else:
                session.add_all(chunks)

    selections = {key: {'chunk_set': chunks[0].chunk_set, 'chunk_count': len(chunks)}
                  for key, chunks in replacements.items()}
    result = await builder.build(public_corpus=release, retain_indexed_nonpublic=True,
                                 public_chunk_sets=selections, expected_source_index=expected_active)
    return {**result, 'public_chunks': sum(len(chunks) for chunks in replacements.values()),
            'public_documents': len(replacements), 'retained_nonpublic_documents': len(retained),
            'chunker': {'mode': options.chunker, 'max_chars': options.max_chars, 'overlap_chars': options.overlap_chars}}


def check_active(index, expected):
    if not expected or index is None or index.id != expected:
        raise ApplicationError('INDEX_ACTIVE_CHANGED', '活动索引与指定的切换基线不一致。', 409)
