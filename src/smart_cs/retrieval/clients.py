"""Model adapters: local-only by default, optional explicit remote API providers."""
import os
import httpx
import numpy as np
from smart_cs.observability.models import local_model
from smart_cs.retrieval.endpoints import validate_local_endpoint
from smart_cs.retrieval.remote import provider as model_provider, remote_config, embedding_identity, parse_rerank_scores
from smart_cs.schemas.errors import ApplicationError


class LocalModels:
    def __init__(self, transport=None):
        self.transport = transport
        self.embedding_provider = model_provider('embedding')
        self.rerank_provider = model_provider('rerank')
        self.embedding_url = os.getenv('RAG_EMBEDDING_URL', 'http://127.0.0.1:61535').rstrip('/')
        self.reranker_url = os.getenv('RAG_RERANKER_URL', 'http://127.0.0.1:61536').rstrip('/')
        if self.embedding_provider == 'remote':
            config = remote_config('embedding')
            self.embedding_url = config['base']
            self.embedding_api_path = config['path']
            self.embedding_api_key = config['key']
            self.embedding_timeout = config['timeout']
            self.embedding_batch = config['batch']
            self.model = config['model']
        else:
            self.embedding_url = validate_local_endpoint(self.embedding_url)
            self.model = os.getenv('RAG_EMBEDDING_MODEL', 'smart-cs-bge-m3')
        if self.rerank_provider == 'remote':
            config = remote_config('rerank')
            self.reranker_url = config['base']
            self.rerank_api_path = config['path']
            self.rerank_api_key = config['key']
            self.rerank_timeout = config['timeout']
            self.rerank_model = config['model']
        else:
            self.reranker_url = validate_local_endpoint(self.reranker_url)
            self.rerank_model = 'bge-reranker-v2-m3'

    @staticmethod
    def vectors(value, count):
        data = np.asarray(value, dtype=np.float32)
        if data.shape != (count, 1024) or not np.isfinite(data).all():
            raise ValueError('Embedding shape/value validation failed')
        norm = np.linalg.norm(data.astype(np.float64), axis=1, keepdims=True)
        if not np.isfinite(norm).all() or (norm <= 0).any():
            raise ValueError('Zero embedding vector')
        return (data / norm).astype(np.float32).tolist()

    def embedding_identity(self):
        if self.embedding_provider == 'remote':
            return embedding_identity({'base': self.embedding_url, 'model': self.model})
        with httpx.Client(trust_env=False, timeout=5, transport=self.transport) as client:
            response = client.get(self.embedding_url + '/api/tags'); response.raise_for_status(); models = response.json()['models']
        match = next((m for m in models if m['name'].removesuffix(':latest') == self.model.removesuffix(':latest')), None)
        if match is None or not match.get('digest'): raise RuntimeError('Configured embedding model is unavailable')
        return {'embedding': self.model + '@' + match['digest'], 'dimensions': 1024}

    @staticmethod
    def _embedding_error(error):
        if isinstance(error, httpx.TimeoutException): return ApplicationError('EMBEDDING_TIMEOUT', '向量服务超时，请稍后重试。', 504)
        if isinstance(error, httpx.HTTPError): return ApplicationError('EMBEDDING_UNAVAILABLE', '向量服务暂时不可用，请稍后重试。', 503)
        return ApplicationError('EMBEDDING_RESPONSE_INVALID', '向量服务返回无效。', 503)

    def _remote_vectors(self, payload, count):
        rows = payload.get('data') if isinstance(payload, dict) else None
        if not isinstance(rows, list) or len(rows) != count:
            raise ApplicationError('EMBEDDING_RESPONSE_INVALID', '向量服务返回无效。', 503)
        if all(isinstance(row, dict) and isinstance(row.get('index'), int) and not isinstance(row.get('index'), bool) for row in rows):
            rows = sorted(rows, key=lambda row: row['index'])
            if [row['index'] for row in rows] != list(range(count)):
                raise ApplicationError('EMBEDDING_RESPONSE_INVALID', '向量服务返回无效。', 503)
        try:
            values = [row['embedding'] if isinstance(row, dict) else None for row in rows]
            return self.vectors(values, count)
        except (KeyError, TypeError, ValueError):
            raise ApplicationError('EMBEDDING_RESPONSE_INVALID', '向量服务返回无效。', 503) from None

    def embed(self, texts):
        if self.embedding_provider == 'remote':
            headers = {'Authorization': 'Bearer ' + self.embedding_api_key, 'Content-Type': 'application/json'}
            vectors = []
            with httpx.Client(trust_env=False, timeout=self.embedding_timeout, transport=self.transport) as client:
                for start in range(0, len(texts), self.embedding_batch):
                    batch = texts[start:start + self.embedding_batch]
                    try:
                        response = client.post(self.embedding_url + self.embedding_api_path, headers=headers,
                                              json={'model': self.model, 'input': batch})
                        response.raise_for_status()
                        payload = response.json()
                    except (httpx.HTTPError, ValueError) as error:
                        raise self._embedding_error(error) from None
                    vectors.extend(self._remote_vectors(payload, len(batch)))
            return vectors
        vectors = []
        with httpx.Client(trust_env=False, timeout=180, transport=self.transport) as client:
            for start in range(0, len(texts), 8):
                batch = texts[start:start+8]
                response = client.post(self.embedding_url + '/api/embed', json={
                    'model': self.model, 'input': batch, 'truncate': False, 'keep_alive': '30m'})
                response.raise_for_status()
                vectors.extend(self.vectors(response.json()['embeddings'], len(batch)))
        return vectors

    @local_model('embedding')
    async def aembed(self, texts):
        if self.embedding_provider == 'remote':
            headers = {'Authorization': 'Bearer ' + self.embedding_api_key, 'Content-Type': 'application/json'}
            vectors = []
            async with httpx.AsyncClient(trust_env=False, timeout=self.embedding_timeout, transport=self.transport) as client:
                for start in range(0, len(texts), self.embedding_batch):
                    batch = texts[start:start + self.embedding_batch]
                    try:
                        response = await client.post(self.embedding_url + self.embedding_api_path, headers=headers,
                                                     json={'model': self.model, 'input': batch})
                        response.raise_for_status()
                        payload = response.json()
                    except (httpx.HTTPError, ValueError) as error:
                        raise self._embedding_error(error) from None
                    vectors.extend(self._remote_vectors(payload, len(batch)))
            return vectors
        async with httpx.AsyncClient(trust_env=False, timeout=180, transport=self.transport) as client:
            response = await client.post(self.embedding_url + '/api/embed', json={
                'model': self.model, 'input': texts, 'truncate': False, 'keep_alive': '30m'})
            response.raise_for_status()
            return self.vectors(response.json()['embeddings'], len(texts))

    def tokenize(self, texts, max_tokens=300, overlap=0):
        if self.rerank_provider != 'local':
            raise ApplicationError('TOKENIZER_UNAVAILABLE', '远端重排序模式不支持本地语义切片分词。', 503)
        with httpx.Client(trust_env=False, timeout=120, transport=self.transport) as client:
            response = client.post(self.reranker_url + '/tokenize', json={
                'texts': texts, 'max_tokens': max_tokens, 'overlap': overlap})
            response.raise_for_status()
            return response.json()['pieces']

    @local_model('reranker')
    async def arerank(self, query, passages):
        if self.rerank_provider == 'remote':
            headers = {'Authorization': 'Bearer ' + self.rerank_api_key, 'Content-Type': 'application/json'}
            try:
                async with httpx.AsyncClient(trust_env=False, timeout=self.rerank_timeout, transport=self.transport) as client:
                    response = await client.post(self.reranker_url + self.rerank_api_path, headers=headers,
                        json={'model': self.rerank_model, 'query': query, 'documents': passages, 'top_n': len(passages)})
                    response.raise_for_status()
                    payload = response.json()
            except httpx.TimeoutException:
                raise ApplicationError('RERANK_TIMEOUT', '重排序服务超时，本次未发布答案。', 504) from None
            except httpx.HTTPError:
                raise ApplicationError('RERANK_UNAVAILABLE', '重排序服务暂时不可用。', 503) from None
            except ValueError:
                raise ApplicationError('RERANK_RESPONSE_INVALID', '重排序结果未通过契约校验。', 503) from None
            try:
                scores, _ = parse_rerank_scores(payload, len(passages))
            except (KeyError, TypeError, ValueError):
                raise ApplicationError('RERANK_RESPONSE_INVALID', '重排序结果未通过契约校验。', 503) from None
            return scores
        async with httpx.AsyncClient(trust_env=False, timeout=120, transport=self.transport) as client:
            response = await client.post(self.reranker_url + '/rerank', json={'query': query, 'passages': passages})
            response.raise_for_status()
            scores = response.json()['scores']
            if len(scores) != len(passages) or not all(np.isfinite(s) for s in scores):
                raise ValueError('Reranker score validation failed')
            return scores

    def identity(self):
        if self.embedding_provider == 'remote':
            embedding = self.embedding_identity()['embedding']
        else:
            with httpx.Client(trust_env=False, timeout=5, transport=self.transport) as client:
                models = client.get(self.embedding_url + '/api/tags').json()['models']
            match = next(m for m in models if m['name'].split(':')[0] == self.model)
            embedding = self.model + '@' + match['digest']
        if self.rerank_provider == 'remote':
            return {'embedding': embedding, 'reranker': self.rerank_model, 'device': 'remote-api', 'dimensions': 1024}
        with httpx.Client(trust_env=False, timeout=5, transport=self.transport) as client:
            health = client.get(self.reranker_url + '/health').json()
        if not health.get('ready'):
            raise RuntimeError('Reranker not ready')
        return {'embedding': embedding, 'reranker': 'bge-reranker-v2-m3', 'device': health['device'], 'dimensions': 1024}
