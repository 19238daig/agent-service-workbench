"""Bindings shared by the database lexical and active-vector retrieval paths."""
from smart_cs.schemas.errors import ApplicationError
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy import text
import httpx
from openai import APIError

LEXICAL_MODE = 'database_lexical_v1'
DENSE_MODES = {'local_bge_m3_pgvector', 'local_bge_m3_bm25_rrf'}
CITATION_FIELDS = ('document_id', 'version', 'page', 'heading', 'url', 'source_url',
                   'collection', 'index_id', 'artifact_sha256', 'locator', 'effective_from', 'effective_until')


def unavailable_reason(error):
    if isinstance(error, ApplicationError):
        if error.code == 'LEXICAL_CAPACITY_EXCEEDED':
            return 'capacity_exceeded'
        if error.code.startswith(('CITATION_', 'INDEX_', 'RETRIEVAL_AUTHORIZATION_', 'INGESTION_BINDING_')):
            return 'not_current'
        return 'retrieval_unavailable'
    if isinstance(error, (SQLAlchemyError, httpx.HTTPError, APIError, TimeoutError, ConnectionError)):
        return 'retrieval_unavailable'
    return None


async def lock_publication(session):
    # Shared counterpart of the transaction lock used by document publication
    # and active-index switches. Hold it until the answer / decision commits.
    if session.get_bind().dialect.name == 'postgresql':
        await session.execute(text('SELECT pg_advisory_xact_lock_shared(684992610715)'))


def metadata(chunk, document, index_id):
    source = document.metadata_json or {}
    return {'document_id': document.id, 'version': document.version, 'page': chunk.source_page,
            'heading': chunk.heading, 'artifact_sha256': document.content_hash, 'anchor': chunk.anchor,
            'kind': chunk.kind, 'locator': chunk.locator, 'index_id': index_id, 'collection': document.domain,
            'effective_from': document.effective_from, 'effective_until': document.effective_until,
            'source_url': source.get('source_url') or source.get('url'),
            'url': f'/api/knowledge/documents/{document.id}/file' + (f'#page={chunk.source_page}' if chunk.source_page else '')}


def validate_citation(citation, chunk, document, index_id):
    current = metadata(chunk, document, index_id)
    if (any(citation.get(key) != current[key] for key in CITATION_FIELDS)
            or citation.get('source') != document.source or citation.get('chunk_sha256') != chunk.content_hash
            or citation.get('block_url') != f'/api/knowledge/documents/{document.id}/chunks/{chunk.id}'):
        raise ApplicationError('CITATION_BINDING_CHANGED', '引用版本、切片或定位已变化，请重新检索。', 409)
    quotes = citation.get('quotes')
    if not isinstance(quotes, list) or not quotes:
        raise ApplicationError('CITATION_QUOTE_INVALID', '引用缺少原文锚点。', 409)
    for quote in quotes:
        start, end = quote.get('start'), quote.get('end')
        if (type(start) is not int or type(end) is not int or not 0 <= start < end <= len(chunk.content)
                or chunk.content[start:end] != quote.get('text')):
            raise ApplicationError('CITATION_QUOTE_INVALID', '引用原文与切片不符。', 409)


async def revalidate_evidence(database, evidence, identity, *, session=None):
    """New evidence records specify the server's adapter. Old grounded records used BGE."""
    citations = evidence.get('citations') or []
    mode = evidence.get('retrieval_mode')
    if mode == LEXICAL_MODE:
        from smart_cs.retrieval.database_lexical import DatabaseLexicalMemory
        await DatabaseLexicalMemory(database).revalidate_citations(citations, identity, session=session)
    elif mode in DENSE_MODES or mode is None:
        from smart_cs.retrieval.dense import DenseRetriever
        await DenseRetriever(database).revalidate_citations(citations, identity, session=session)
    else:
        raise ApplicationError('CITATION_SOURCE_UNKNOWN', '引用来源未经服务端核验。', 409)
