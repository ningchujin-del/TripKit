"""Dedicated OpenAI-compatible embeddings; never reuses a chat key or invents vectors."""
import hashlib
import json
import math
from urllib.parse import urlsplit
import httpx
from app.core.config import settings


class EmbeddingError(Exception):
    pass


class EmbeddingProvider:
    def __init__(self, config=None, client=None):
        self.config = config or settings
        self.client = client

    @property
    def configured(self):
        c = self.config
        return bool(c.embedding_base_url and c.embedding_model and c.embedding_dimensions)

    @property
    def profile(self):
        c = self.config
        value = [c.embedding_base_url.rstrip('/'), c.embedding_model, c.embedding_dimensions]
        return hashlib.sha256(json.dumps(value).encode()).hexdigest()

    async def embed(self, texts):
        if not self.configured:
            raise EmbeddingError('请配置 EMBEDDING_BASE_URL、EMBEDDING_MODEL、EMBEDDING_DIMENSIONS 和服务所需的 API Key')
        c = self.config
        url = c.embedding_base_url.rstrip('/')
        parsed = urlsplit(url)
        if parsed.scheme not in ('http', 'https') or not parsed.netloc or parsed.username or parsed.password or parsed.query or parsed.fragment:
            raise EmbeddingError('Embedding Base URL 格式无效')
        if not url.endswith('/embeddings'):
            url += '/embeddings'
        headers = {}
        if key := c.embedding_api_key.get_secret_value():
            headers['Authorization'] = 'Bearer ' + key
        client = self.client or httpx.AsyncClient(timeout=c.embedding_timeout_seconds)
        vectors = []
        try:
            for start in range(0, len(texts), 10):
                batch = texts[start:start + 10]
                payload = dict(model=c.embedding_model, input=batch, encoding_format='float')
                if c.embedding_send_dimensions:
                    payload['dimensions'] = c.embedding_dimensions
                response = await client.post(url, headers=headers, json=payload)
                if response.status_code >= 400:
                    raise EmbeddingError(f'Embedding 服务请求失败（HTTP {response.status_code}），请检查模型、鉴权或配额')
                data = response.json()['data']
                if not isinstance(data, list) or len(data) != len(batch):
                    raise ValueError()
                ordered = sorted(data, key=lambda row: row['index'])
                if [row['index'] for row in ordered] != list(range(len(batch))):
                    raise ValueError()
                for row in ordered:
                    vector = row['embedding']
                    if (not isinstance(vector, list) or len(vector) != c.embedding_dimensions
                            or any(type(x) not in (int, float) or not math.isfinite(x) for x in vector)
                            or sum(float(x)**2 for x in vector) <= 0):
                        raise ValueError()
                    vectors.append(vector)
            return vectors
        except (httpx.HTTPError, TimeoutError):
            raise EmbeddingError('Embedding 服务连接失败或超时，请稍后重试') from None
        except (ValueError, KeyError, TypeError, OverflowError):
            raise EmbeddingError('Embedding 返回的数量、维度或数值无效，请核对向量模型配置') from None
        finally:
            if self.client is None:
                await client.aclose()
