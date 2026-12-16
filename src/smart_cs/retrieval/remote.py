"""Opt-in remote HTTPS API configuration for embedding and rerank providers.

Local Ollama/cross-encoder remains the default. Remote mode is explicit and
keeps credentials in environment variables; identities never include API keys.
"""
import math
import os
from smart_cs.retrieval.endpoints import validate_remote_api_url

PROVIDERS={'embedding':'RAG_EMBEDDING','rerank':'RAG_RERANK'}


def provider(kind, env=None):
    if kind not in PROVIDERS:
        raise ValueError('Unknown model provider kind')
    source=os.environ if env is None else env
    key=PROVIDERS[kind]+'_PROVIDER'
    value=(source.get(key) or 'local').strip().lower()
    if value not in {'local','remote'}:
        raise ValueError(f'{key} must be local or remote')
    return value


def remote_config(kind, env=None):
    if kind not in PROVIDERS:
        raise ValueError('Unknown model provider kind')
    source=os.environ if env is None else env
    prefix=PROVIDERS[kind]
    base=(source.get(prefix+'_API_URL') or source.get('RAG_REMOTE_API_URL') or '').strip()
    if not base:
        raise ValueError(f'{prefix}_API_URL or RAG_REMOTE_API_URL is required when {prefix}_PROVIDER=remote')
    base=validate_remote_api_url(base)
    key=(source.get(prefix+'_API_KEY') or source.get('RAG_REMOTE_API_KEY') or '').strip()
    if not key:
        raise ValueError(f'{prefix}_API_KEY or RAG_REMOTE_API_KEY is required when {prefix}_PROVIDER=remote')
    default_model='bge-m3' if kind=='embedding' else 'bge-reranker-v2-m3'
    model=(source.get(prefix+'_MODEL') or default_model).strip()
    if not model:
        raise ValueError(f'{prefix}_MODEL is required when {prefix}_PROVIDER=remote')
    default_path='embeddings' if kind=='embedding' else 'rerank'
    path='/'+(source.get(prefix+'_API_PATH') or default_path).strip('/')
    try:
        timeout=float(source.get('RAG_REMOTE_TIMEOUT','60'))
    except (TypeError,ValueError):
        raise ValueError('RAG_REMOTE_TIMEOUT must be a number') from None
    if not 0<timeout<=600:
        raise ValueError('RAG_REMOTE_TIMEOUT must be between 0 and 600 seconds')
    config={'base':base,'key':key,'model':model,'path':path,'timeout':timeout}
    if kind=='embedding':
        try:
            batch=int(source.get('RAG_EMBEDDING_API_BATCH','16'))
        except (TypeError,ValueError):
            raise ValueError('RAG_EMBEDDING_API_BATCH must be an integer') from None
        if not 1<=batch<=64:
            raise ValueError('RAG_EMBEDDING_API_BATCH must be between 1 and 64')
        config['batch']=batch
    return config


def embedding_identity(config):
    return {'embedding':f"remote-api:{config['base']}|{config['model']}",'dimensions':1024}


def parse_rerank_scores(payload, count):
    """Accept common rerank API envelopes and return scores in passage order."""
    if count < 1 or not isinstance(payload, dict):
        raise ValueError('Invalid rerank payload')
    if isinstance(payload.get('scores'), list):
        raw = payload['scores']
        if len(raw) != count:
            raise ValueError('Invalid rerank score count')
    else:
        rows = payload.get('results')
        if not isinstance(rows, list):
            rows = payload.get('data')
        if not isinstance(rows, list) or len(rows) != count:
            raise ValueError('Invalid rerank result count')
        values = [None] * count
        for row in rows:
            if not isinstance(row, dict):
                raise ValueError('Invalid rerank result row')
            index = row.get('index')
            value = row.get('relevance_score', row.get('score', row.get('rerank_score')))
            if not isinstance(index, int) or isinstance(index, bool) or not 0 <= index < count or values[index] is not None:
                raise ValueError('Invalid rerank result index')
            values[index] = value
        if any(value is None for value in values):
            raise ValueError('Missing rerank score')
        raw = values
    numbers = []
    for value in raw:
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise ValueError('Invalid rerank score type')
        number = float(value)
        if not math.isfinite(number):
            raise ValueError('Invalid rerank score value')
        numbers.append(number)
    if all(0.0 <= number <= 1.0 for number in numbers):
        return numbers, 'provider'
    normalized = [1.0 / (1.0 + math.exp(-max(-60.0, min(60.0, number)))) for number in numbers]
    return normalized, 'sigmoid'
