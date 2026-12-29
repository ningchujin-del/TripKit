"""DashScope native multimodal API; never compare its vectors with text-v4 vectors."""
import base64
import hashlib
import json
import math
from urllib.parse import urlsplit
import httpx
from app.core.config import settings
from app.services.embeddings import EmbeddingError


class VisualEmbeddingProvider:
    def __init__(self, config=None, client=None):
        self.config = config or settings
        self.client = client

    @property
    def key(self):
        return self.config.vl_embedding_api_key.get_secret_value() or self.config.embedding_api_key.get_secret_value()

    @property
    def configured(self):
        c = self.config
        return bool(c.vl_embedding_enabled and c.vl_embedding_url and c.vl_embedding_model and self.key)

    @property
    def profile(self):
        c = self.config
        return hashlib.sha256(json.dumps([c.vl_embedding_url.rstrip('/'), c.vl_embedding_model,
            c.vl_embedding_dimensions, 'independent-images-v1']).encode()).hexdigest()

    async def embed_images(self, images):
        return await self.embed([{'image': 'data:' + mime + ';base64,' + base64.b64encode(data).decode('ascii')}
            for data, mime in images])

    async def embed_query(self, question):
        return (await self.embed([{'text': question}]))[0]

    async def embed(self, contents):
        if not self.configured:
            raise EmbeddingError('图片向量服务未配置，请设置 VL_EMBEDDING_ENABLED 和百炼 API Key')
        c = self.config
        parsed = urlsplit(c.vl_embedding_url)
        if parsed.scheme != 'https' or not parsed.netloc or parsed.username or parsed.password or parsed.query or parsed.fragment:
            raise EmbeddingError('图片向量接口地址无效，请使用 HTTPS 原生多模态接口')
        client = self.client or httpx.AsyncClient(timeout=c.vl_embedding_timeout_seconds)
        result = []
        try:
            # At most ten images per request. Smaller batches also bound request size.
            for start in range(0, len(contents), 4):
                batch = contents[start:start + 4]
                r = await client.post(c.vl_embedding_url, headers={'Authorization': 'Bearer ' + self.key},
                    json={'model': c.vl_embedding_model, 'input': {'contents': batch},
                          'parameters': {'dimension': c.vl_embedding_dimensions, 'enable_fusion': False}})
                if r.status_code >= 400:
                    raise EmbeddingError(f'图片 Embedding 服务请求失败（HTTP {r.status_code}），请检查模型权限、鉴权或配额')
                rows = r.json()['output']['embeddings']
                if not isinstance(rows, list) or len(rows) != len(batch):
                    raise ValueError()
                rows = sorted(rows, key=lambda row: row['index'])
                if [row['index'] for row in rows] != list(range(len(batch))):
                    raise ValueError()
                for row in rows:
                    vector = row['embedding']
                    if (not isinstance(vector, list) or len(vector) != c.vl_embedding_dimensions
                            or any(type(x) not in (int, float) or not math.isfinite(x) for x in vector)
                            or sum(float(x)**2 for x in vector) <= 0):
                        raise ValueError()
                    result.append(vector)
            return result
        except (httpx.HTTPError, TimeoutError):
            raise EmbeddingError('图片 Embedding 服务连接失败或超时，可重新索引重试') from None
        except (KeyError, ValueError, TypeError, OverflowError):
            raise EmbeddingError('图片 Embedding 返回的数量、维度或数值无效') from None
        finally:
            if self.client is None:
                await client.aclose()
