"""City-scoped ingestion, durable indexing jobs and pgvector cosine retrieval."""
import asyncio
import hashlib
import logging
from datetime import UTC, datetime
from sqlalchemy import cast, delete, func, or_, select
from sqlalchemy.orm import object_session
from pgvector.sqlalchemy import Vector
from app.core.config import settings
from app.models.attraction import Attraction
from app.models.destination import Destination
from app.models.knowledge import KnowledgeSource, KnowledgeChunk, KnowledgeImage
from app.services.embeddings import EmbeddingProvider, EmbeddingError
from app.services.knowledge_text import chunks
from app.services.knowledge_facts import attraction_facts, facts_content, import_provenance

logger = logging.getLogger(__name__)


def fingerprint(text):
    return hashlib.sha256(text.encode('utf-8')).hexdigest()


def invalidate(db, source):
    db.execute(delete(KnowledgeChunk).where(KnowledgeChunk.source_id == source.id))
    source.revision += 1
    source.chunk_count = 0
    source.attempts = 0
    source.status = 'pending' if source.active else 'disabled'
    source.error = ''
    source.updated_at = datetime.now(UTC)
    images = db.scalars(select(KnowledgeImage).where(KnowledgeImage.source_id == source.id))
    for image in images:
        image.revision = source.revision
        if image.status == 'processing':
            image.status = 'pending' if source.active else 'disabled'
            image.error = ''


def invalidate_images(db, source):
    images = db.scalars(select(KnowledgeImage).where(KnowledgeImage.source_id == source.id))
    for image in images:
        image.revision = source.revision
        image.status = 'pending' if source.active else 'disabled'
        image.embedding = None
        image.embedding_profile = ''
        image.error = ''


def queue_attraction(db, attraction, destination, *, provenance=None):
    db.flush()
    facts = attraction_facts(attraction, destination)
    text = facts_content(facts)
    row = db.scalar(select(KnowledgeSource).where(KnowledgeSource.attraction_id == attraction.id).with_for_update())
    if not row:
        row = KnowledgeSource(source_key=f'attraction:{attraction.id}', region=destination.city,
            title=attraction.name, kind='attraction', attraction_id=attraction.id,
            created_by_id=attraction.managed_by_id, content=text, content_hash=fingerprint(text),
            facts=facts, provenance=provenance or dict(kind='manual', notice='地方文旅管理员维护的景点资料'))
        db.add(row)
    elif row.content_hash != fingerprint(text) or row.region != destination.city or row.facts != facts:
        row.title, row.region, row.content, row.content_hash = attraction.name, destination.city, text, fingerprint(text)
        row.facts = facts
        if provenance is not None:
            row.provenance = provenance
        invalidate(db, row)
    elif provenance is not None and row.provenance != provenance:
        # Backfill known document provenance without paying to re-embed unchanged
        # scenic text. Only existing document import reports establish this link.
        row.provenance = provenance
    return row


def remove_attraction_sources(db, ids):
    from app.models.tourist_contribution import TouristContribution
    tourist_ids=select(TouristContribution.knowledge_source_id).where(TouristContribution.attraction_id.in_(ids))
    selected=or_(KnowledgeSource.attraction_id.in_(ids),KnowledgeSource.id.in_(tourist_ids))
    source_ids = select(KnowledgeSource.id).where(selected)
    db.execute(delete(KnowledgeChunk).where(KnowledgeChunk.source_id.in_(source_ids)))
    db.execute(delete(KnowledgeImage).where(KnowledgeImage.source_id.in_(source_ids)))
    db.execute(delete(KnowledgeSource).where(selected))


def sync_attractions(db):
    origins = {}
    linked = {s.attraction_id for s in db.scalars(select(KnowledgeSource).where(KnowledgeSource.kind == 'attraction'))
              if (s.provenance or {}).get('kind') == 'document_import'}
    for source in db.scalars(select(KnowledgeSource).where(KnowledgeSource.kind == 'document', KnowledgeSource.import_attractions.is_(True))):
        if (source.import_report or {}).get('source_revision', 1) != source.revision:
            continue  # Never relabel older imported facts as a newer document.
        for item in (source.import_report or {}).get('created', []):
            if type(item.get('id')) is int:
                origins.setdefault(item['id'], source)
    for a, d in db.execute(select(Attraction, Destination).join(Destination).where(Attraction.managed_by_id.is_not(None))):
        original = origins.get(a.id) if a.id not in linked else None
        queue_attraction(db, a, d, provenance=import_provenance(original, a.name, a.address) if original and original.region == d.city else None)


def source_json(row):
    db = object_session(row)
    counts = dict(db.execute(select(KnowledgeImage.status, func.count()).where(
        KnowledgeImage.source_id == row.id).group_by(KnowledgeImage.status)).all()) if db else {}
    image_count = sum(counts.values())
    image_status = next((status for status in ('processing', 'pending', 'failed', 'ready', 'disabled') if counts.get(status)), 'none')
    if image_status == 'failed' and counts.get('ready'):
        image_status = 'partial'
    return dict(id=row.id, region=row.region, title=row.title, kind=row.kind, filename=row.filename,
        attraction_id=row.attraction_id, active=row.active, status=row.status, error=row.error,
        revision=row.revision, chunk_count=row.chunk_count, characters=len(row.content),
        updated_at=row.updated_at, embedding_profile=row.embedding_profile,
        import_attractions=row.import_attractions, import_status=row.import_status, import_report=row.import_report,
        image_count=image_count, image_ready_count=counts.get('ready', 0), image_status=image_status)


async def index_one(factory, provider):
    """Release the DB transaction before network I/O; publish only a current revision."""
    with factory() as db:
        row = db.scalar(select(KnowledgeSource).where(KnowledgeSource.active.is_(True),
            KnowledgeSource.status == 'pending').order_by(KnowledgeSource.id).with_for_update(skip_locked=True).limit(1))
        if row is None:
            return False
        ident, revision, content = row.id, row.revision, row.content
        facts = dict(row.facts or {})
        collection = row.kind == 'collection' and row.import_attractions
        imported_document = row.kind == 'document' and row.import_attractions and row.import_status == 'ready'
        needs_import = collection and row.import_status != 'ready'
        if needs_import:
            row.import_status = 'processing'
        elif row.kind == 'document' and row.import_attractions and not imported_document:
            row.import_status = 'skipped'
        row.status, row.error = 'processing', ''
        row.attempts += 1
        db.commit()
    try:
        if needs_import:
            from app.services.scenic_collection import collect_source
            imported = await collect_source(factory, ident, revision, provider.config)
            if not imported:
                return True  # Source was changed/deleted during extraction.
        # Imported attractions own the canonical text. Keep the parent document
        # only for provenance and independent image embeddings, avoiding repeats.
        parts = [] if collection or imported_document else chunks(content)
        vectors = await provider.embed(parts) if parts else []
        if len(vectors) != len(parts):
            raise EmbeddingError('正文分块或向量数量无效')
        with factory() as db:
            row = db.scalar(select(KnowledgeSource).where(KnowledgeSource.id == ident).with_for_update())
            if row and row.active and row.revision == revision and row.status == 'processing':
                db.execute(delete(KnowledgeChunk).where(KnowledgeChunk.source_id == ident))
                db.add_all([KnowledgeChunk(source_id=ident, ordinal=i, revision=revision,
                    content=part, facts=facts, embedding=vector, embedding_profile=provider.profile)
                    for i, (part, vector) in enumerate(zip(parts, vectors))])
                row.status = 'imported' if collection or imported_document else ('ready' if parts else 'empty')
                row.embedding_profile, row.chunk_count, row.error = provider.profile, len(parts), ''
                row.updated_at = datetime.now(UTC)
                db.commit()
    except BaseException as exc:
        with factory() as db:
            row = db.scalar(select(KnowledgeSource).where(KnowledgeSource.id == ident).with_for_update())
            if row and row.revision == revision and row.status == 'processing':
                if collection and row.import_status == 'processing':
                    row.import_status = 'pending' if isinstance(exc, asyncio.CancelledError) else 'failed'
                row.status = 'pending' if isinstance(exc, asyncio.CancelledError) else 'failed'
                row.error = str(exc)[:300] if isinstance(exc, EmbeddingError) else '向量入库失败，请检查服务和数据库后重试'
                db.commit()
        if isinstance(exc, (asyncio.CancelledError, KeyboardInterrupt, SystemExit)):
            raise
        logger.warning('Knowledge source %s indexing failed (%s)', ident, type(exc).__name__)
    return True


class KnowledgeWorker:
    def __init__(self):
        self.task = None

    def start(self, factory):
        with factory() as db:
            sync_attractions(db)
            for row in db.scalars(select(KnowledgeSource).where(KnowledgeSource.status == 'processing')):
                row.status = 'pending' if row.active else 'disabled'
                if row.import_status == 'processing':
                    row.import_status = 'pending'
            provider = EmbeddingProvider()
            if provider.configured:
                for row in db.scalars(select(KnowledgeSource).where(KnowledgeSource.active.is_(True),
                        KnowledgeSource.status == 'ready', KnowledgeSource.embedding_profile != provider.profile)):
                    invalidate(db, row)
            from app.services.knowledge_visual import recover_images
            recover_images(db)
            db.commit()
        self.task = asyncio.create_task(self.run(factory))

    async def run(self, factory):
        await asyncio.gather(self.run_text(factory), self.run_images(factory))

    async def run_text(self, factory):
        provider = EmbeddingProvider()
        while True:
            try:
                if settings.rag_enabled and provider.configured and await index_one(factory, provider):
                    continue
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.warning('Knowledge worker unavailable (%s)', type(exc).__name__)
            await asyncio.sleep(3)

    async def run_images(self, factory):
        from app.services.knowledge_visual import index_images
        from app.services.visual_embeddings import VisualEmbeddingProvider
        provider = VisualEmbeddingProvider()
        while True:
            try:
                if settings.rag_enabled and provider.configured and await index_images(factory, provider):
                    continue
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.warning('Image knowledge worker unavailable (%s)', type(exc).__name__)
            await asyncio.sleep(3)

    async def stop(self):
        if self.task:
            self.task.cancel()
            await asyncio.gather(self.task, return_exceptions=True)
            self.task = None


worker = KnowledgeWorker()


async def retrieve_text(factory, city, question, *, provider=None, top_k=None, attraction_ids=None, canonical_only=False):
    provider = provider or EmbeddingProvider()
    c = provider.config
    if not c.rag_enabled:
        return dict(status='disabled', notice='文旅知识检索已关闭', sources=[])
    if not provider.configured:
        return dict(status='unconfigured', notice='Embedding 服务尚未配置，无法生成有景点证据的攻略', sources=[])
    with factory() as db:
        if db.bind.dialect.name != 'postgresql':
            return dict(status='unavailable', notice='向量检索需要 PostgreSQL pgvector', sources=[])
        eligible = [KnowledgeSource.region == city, KnowledgeSource.active.is_(True),
                    KnowledgeSource.status == 'ready', KnowledgeSource.embedding_profile == provider.profile,
                    KnowledgeChunk.revision == KnowledgeSource.revision,
                    KnowledgeChunk.embedding_profile == provider.profile]
        if attraction_ids is not None:
            eligible.append(or_(KnowledgeSource.kind != 'attraction', KnowledgeSource.attraction_id.in_(attraction_ids)))
        if canonical_only:
            eligible.append(KnowledgeSource.kind == 'attraction')
        exists = db.scalar(select(KnowledgeChunk.id).join(KnowledgeSource).where(*eligible).limit(1))
    if not exists:
        return dict(status='empty', notice='本市暂无已完成向量化的可引用资料', sources=[])
    vector = (await provider.embed([question]))[0]
    distance = cast(KnowledgeChunk.embedding, Vector()).cosine_distance(vector)
    # Exact cosine Top-K: city/profile predicates are applied before ranking.
    with factory() as db:
        rows = db.execute(select(KnowledgeChunk, KnowledgeSource, distance.label('distance'))
            .join(KnowledgeSource).where(*eligible, distance <= 1-c.rag_min_similarity)
            .order_by(distance, KnowledgeChunk.id).limit((top_k or c.rag_top_k) * (4 if canonical_only else 1))).all()
        sources = [dict(citation=f'K{s.id}-{p.ordinal}-v{s.revision}', source_id=s.id, chunk_id=p.id, title=s.title,
            kind=s.kind, region=s.region, revision=s.revision, chunk=p.ordinal,
            attraction_id=s.attraction_id, text=p.content, similarity=round(1-float(d), 6),
            channel='text', model=c.embedding_model, embedding_profile=p.embedding_profile,
            facts=p.facts or {}, content_hash=s.content_hash, filename=s.filename or (s.provenance or {}).get('filename',''),
            provenance=s.provenance or {}) for p, s, d in rows]
        if canonical_only:
            first_per_attraction = {}
            for hit in sources:
                first_per_attraction.setdefault(hit['attraction_id'], hit)
            sources = list(first_per_attraction.values())[:top_k or c.rag_top_k]
    return dict(status='ready' if sources else 'empty', notice=f'检索到 {len(sources)} 段本市文旅资料', sources=sources)


def fuse_results(channels, top_k):
    """Reciprocal rank fusion: raw cosine scores from different spaces are not comparable."""
    fused = {}
    for result in channels:
        for rank, hit in enumerate(result.get('sources', []), 1):
            key = hit['citation']
            row = fused.setdefault(key, dict(hit, fusion_score=0.))
            row['fusion_score'] += 1 / (60 + rank)
    return sorted(fused.values(), key=lambda row: -row['fusion_score'])[:top_k]


async def retrieve(factory, city, question, *, provider=None, visual_provider=None, top_k=None, attraction_ids=None, require_attractions=False):
    from app.services.knowledge_visual import retrieve_images
    from app.services.visual_embeddings import VisualEmbeddingProvider
    provider = provider or EmbeddingProvider()
    c = provider.config
    visual_provider = visual_provider or VisualEmbeddingProvider(c)
    if not c.rag_enabled:
        return dict(status='disabled', notice='文旅知识检索已关闭', sources=[])
    limit = top_k or c.rag_top_k
    text_query = retrieve_text(factory, city, question, provider=provider, top_k=limit,
        attraction_ids=attraction_ids, canonical_only=require_attractions)

    async def images():
        if not require_attractions:
            return await retrieve_images(factory, city, question, provider=visual_provider,
                                         top_k=limit, attraction_ids=attraction_ids)
        try:
            async with asyncio.timeout(3):
                return await retrieve_images(factory, city, question, provider=visual_provider,
                                             top_k=limit, attraction_ids=attraction_ids)
        except TimeoutError:
            return dict(status='unavailable', notice='图片检索超时', sources=[])

    results = await asyncio.gather(text_query, images(), return_exceptions=True)
    channels = {}
    for name, result in zip(('text', 'image'), results):
        if isinstance(result, BaseException):
            if isinstance(result, asyncio.CancelledError):
                raise result
            logger.warning('%s retrieval failed (%s)', name, type(result).__name__)
            result = dict(status='failed', notice=str(result) if isinstance(result, EmbeddingError) else '检索暂不可用', sources=[])
        channels[name] = result
    sources = fuse_results(channels.values(), limit)
    if require_attractions:
        # Images may support citations, but image similarity alone cannot grant
        # an attraction identity or displace all structured scenic text evidence.
        canonical = channels['text'].get('sources', [])
        images = [s for s in sources if s['channel'] == 'image']
        text_count = max(1, limit - min(1, len(images)))
        sources = (canonical[:text_count] + images)[:limit]
    unavailable = [f'{"文字" if name == "text" else "图片"}：{result["notice"]}'
        for name, result in channels.items() if result['status'] in ('failed', 'unconfigured', 'unavailable')]
    notice = f'检索到 {sum(s.get("channel") == "text" for s in sources)} 段文字、{sum(s.get("channel") == "image" for s in sources)} 张图片参考'
    if unavailable:
        notice += '；' + '；'.join(unavailable)
    return dict(status='ready' if sources else 'empty', notice=notice, sources=sources, storage='pgvector',
        fusion='scenic_text_priority' if require_attractions else 'reciprocal_rank',
        channels={name: {k: v for k, v in result.items() if k != 'sources'} for name, result in channels.items()})
