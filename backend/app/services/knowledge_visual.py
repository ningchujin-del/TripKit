"""Independent image jobs and city-scoped text-to-image retrieval."""
import asyncio
from sqlalchemy import and_, cast, or_, select
from pgvector.sqlalchemy import Vector
from app.models.knowledge import KnowledgeSource, KnowledgeImage
from app.services.embeddings import EmbeddingError
from app.services.visual_embeddings import VisualEmbeddingProvider


def recover_images(db):
    provider = VisualEmbeddingProvider()
    for image, source in db.execute(select(KnowledgeImage, KnowledgeSource).join(KnowledgeSource)):
        if image.status == 'processing' or (provider.configured and image.status == 'ready' and image.embedding_profile != provider.profile):
            image.status = 'pending' if source.active else 'disabled'
            image.embedding, image.embedding_profile, image.error = None, '', ''
            image.revision = source.revision


async def index_images(factory, provider):
    with factory() as db:
        images = list(db.scalars(select(KnowledgeImage).join(KnowledgeSource).where(
            KnowledgeSource.active.is_(True), KnowledgeImage.status == 'pending',
            KnowledgeImage.revision == KnowledgeSource.revision).order_by(KnowledgeImage.id)
            .with_for_update(skip_locked=True, of=KnowledgeImage).limit(4)))
        if not images:
            return False
        snapshots = [(im.id, im.source_id, im.revision, im.data, im.mime) for im in images]
        for im in images:
            im.status, im.error = 'processing', ''
        db.commit()
    try:
        vectors = await provider.embed_images([(data, mime) for _, _, _, data, mime in snapshots])
        if len(vectors) != len(snapshots):
            raise EmbeddingError('图片向量返回数量不一致')
        for (ident, source_id, revision, _, _), vector in zip(snapshots, vectors):
            with factory() as db:
                # Match the lock order used by source edits/deletions.
                source = db.scalar(select(KnowledgeSource).where(KnowledgeSource.id == source_id).with_for_update())
                image = db.get(KnowledgeImage, ident)
                if source and source.active and source.revision == revision and image and image.revision == revision and image.status == 'processing':
                    image.embedding, image.embedding_profile = vector, provider.profile
                    image.status, image.error = 'ready', ''
                    db.commit()
    except BaseException as exc:
        for ident, source_id, revision, _, _ in snapshots:
            with factory() as db:
                source = db.scalar(select(KnowledgeSource).where(KnowledgeSource.id == source_id).with_for_update())
                image = db.get(KnowledgeImage, ident)
                if source and source.revision == revision and image and image.revision == revision and image.status == 'processing':
                    image.status = 'pending' if isinstance(exc, asyncio.CancelledError) else 'failed'
                    image.error = str(exc)[:300] if isinstance(exc, EmbeddingError) else '图片向量入库失败，请重新索引重试'
                    db.commit()
        if isinstance(exc, (asyncio.CancelledError, KeyboardInterrupt, SystemExit)):
            raise
    return True


async def retrieve_images(factory, city, question, *, provider=None, top_k=None, attraction_ids=None, source_kinds=None):
    provider = provider or VisualEmbeddingProvider()
    if not provider.configured:
        return dict(status='unconfigured', notice='图片向量服务未启用或未配置', sources=[])
    c = provider.config
    eligible = [KnowledgeSource.region == city, KnowledgeSource.active.is_(True),
        KnowledgeImage.status == 'ready', KnowledgeImage.revision == KnowledgeSource.revision,
        KnowledgeImage.embedding_profile == provider.profile]
    if attraction_ids is not None:
        eligible.append(or_(KnowledgeSource.kind.not_in(['attraction','tourist_photo']),
            KnowledgeSource.attraction_id.in_(attraction_ids),
            and_(KnowledgeSource.kind=='tourist_photo',KnowledgeSource.facts['attraction_id'].as_integer().in_(attraction_ids))))
    if source_kinds:
        eligible.append(KnowledgeSource.kind.in_(source_kinds))
    from app.models.tourist_contribution import TouristContribution
    from app.models.user import User
    # A retired/replaced/deleted upload cannot be recommended while an old
    # embedding is still present. Check its publication and account every read.
    approved_photo=select(TouristContribution.id).join(User,TouristContribution.user_id==User.id).where(
        TouristContribution.knowledge_source_id==KnowledgeSource.id,TouristContribution.status=='approved',
        User.status=='active').exists()
    eligible.append(or_(KnowledgeSource.kind!='tourist_photo',approved_photo))
    with factory() as db:
        if db.bind.dialect.name != 'postgresql':
            return dict(status='unavailable', notice='图片向量检索需要 PostgreSQL pgvector', sources=[])
        if not db.scalar(select(KnowledgeImage.id).join(KnowledgeSource).where(*eligible).limit(1)):
            return dict(status='empty', notice='本市暂无完成向量化的文档图片', sources=[])
    vector = await provider.embed_query(question)
    distance = cast(KnowledgeImage.embedding, Vector()).cosine_distance(vector)
    with factory() as db:
        rows = db.execute(select(KnowledgeImage, KnowledgeSource, distance.label('distance')).join(KnowledgeSource)
            .where(*eligible, distance <= 1 - c.vl_embedding_min_similarity).order_by(distance, KnowledgeImage.id)
            .limit(top_k or c.rag_top_k)).all()
        sources = [dict(citation=f'KI{s.id}-{image.ordinal}-v{s.revision}', source_id=s.id,
            title=s.title, kind=s.kind, region=s.region, revision=s.revision,
            attraction_id=s.attraction_id or (s.facts or {}).get('attraction_id'), channel='image', model=c.vl_embedding_model,
            image_id=image.id, page=image.page, similarity=round(1-float(d), 6),
            provenance=s.provenance or {},
            text=('游客实拍配图，说明由上传者提供：\n'+image.context if s.kind=='tourist_photo' else
                f'文档图片 {image.ordinal+1}'+(f'，第 {image.page} 页' if image.page else '')+
                '。以下是原文所在页或相邻段落的文字，并非图片内容描述：\n'+image.context))
            for image, s, d in rows]
    return dict(status='ready' if sources else 'empty', notice=f'检索到 {len(sources)} 张本市文旅图片', sources=sources)
