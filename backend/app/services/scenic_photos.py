"""Photo evidence is persisted separately from authoritative attraction facts."""
import asyncio
import base64
from datetime import UTC, datetime
from uuid import uuid4
from app.models.scenic_evidence import ToolScenicEvidence


async def enrich_photos(factory, config, city, attractions, gateway=None):
    async def query(call):
        try:
            return await call()
        except Exception:
            return None

    eligible = [row for row in attractions if not (
        row.get('image_url') and row.get('image_kind') == 'admin_cover')]
    tourist = await query(lambda: recommend_tourist_photos(factory, config, city, eligible)) or {}
    remaining = [row for row in eligible if row.get('attraction_id') not in tourist]
    knowledge = await query(lambda: knowledge_photos(factory, config, city, remaining)) or {}
    selected = []
    for row in attractions:
        name = row['name']
        if row.get('image_url') and row.get('image_kind') == 'admin_cover':
            row.update(image_source='regional_database', photo_status='available')
            continue
        photo = tourist.get(row.get('attraction_id')) or knowledge.get(row.get('attraction_id'))
        if not photo:
            row.update(photo_status='unavailable', image_url='', image_source='', image_kind='illustration')
            continue
        photo = {**photo, 'id': 'img-'+uuid4().hex, 'city': city, 'name': name,
                 'fetched_at': datetime.now(UTC).isoformat()}
        selected.append((row, photo))
    if selected:
        with factory() as db:
            db.add_all(ToolScenicEvidence(id=photo['id'], city=city, facts=photo,
                       evidence={'kind': 'photo', 'source': photo['provider']}) for _, photo in selected)
            db.commit()
    for row, photo in selected:
        row.update(photo=photo,image_url=photo['url'],image_source=photo['source_url'],
            image_kind=photo['kind'],photo_status='available')
    return attractions


async def knowledge_photos(factory, config, city, attractions):
    from app.models.knowledge import KnowledgeImage, KnowledgeSource
    from app.services.guide_media import _thumbnail
    from app.services.knowledge_visual import retrieve_images
    from app.services.visual_embeddings import VisualEmbeddingProvider

    names = {row['attraction_id']: row['name'] for row in attractions if type(row.get('attraction_id')) is int}
    if not names:
        return {}
    hits = await retrieve_images(factory, city, city+' '+ ' '.join(names.values())+' 景点实景',
        provider=VisualEmbeddingProvider(config), top_k=min(200, len(names)*12), attraction_ids=list(names))
    result = {}
    with factory() as db:
        for hit in hits.get('sources', []):
            ident = hit['attraction_id']
            if ident not in names or ident in result:
                continue
            source = db.get(KnowledgeSource, hit['source_id'])
            image = db.get(KnowledgeImage, hit['image_id'])
            if (not source or not source.active or source.region != city or source.revision != hit['revision']
                    or not image or image.source_id != source.id or image.revision != source.revision
                    or image.status != 'ready'):
                continue
            if source.kind == 'tourist_photo':
                continue
            provenance = hit['provenance']
            original = provenance.get('source_url') or provenance.get('url')
            if not original:
                original = f'/api/admin/knowledge/{source.id}/images/{image.id}'
            try:
                content = await asyncio.to_thread(_thumbnail, image.data)
            except (OSError, ValueError):
                continue
            result[ident] = dict(url='data:image/jpeg;base64,'+base64.b64encode(content).decode('ascii'),
                source_url=original, caption=names[ident], kind='kb_photo', provider='knowledge_image', citation_id=hit['citation'])
    return result


async def recommend_tourist_photos(factory,config,city,attractions,*,provider=None):
    from sqlalchemy import select
    from app.models.tourist_contribution import TouristContribution
    from app.services.knowledge_visual import retrieve_images
    ids=[r['attraction_id'] for r in attractions if type(r.get('attraction_id')) is int]
    if not ids:return {}
    with factory() as db:
        if not db.scalar(select(TouristContribution.id).where(TouristContribution.attraction_id.in_(ids),
                TouristContribution.city==city,TouristContribution.kind=='photo',TouristContribution.status=='approved').limit(1)):
            return {}
    from app.services.visual_embeddings import VisualEmbeddingProvider
    provider=provider or VisualEmbeddingProvider(config)
    hits=await retrieve_images(factory,city,city+' '+ ' '.join(r['name'] for r in attractions)+' 游客实拍景点照片',
        provider=provider,top_k=min(1000,max(20,len(ids)*8)),attraction_ids=ids,source_kinds=['tourist_photo'])
    by_id={r['attraction_id']:r for r in attractions if type(r.get('attraction_id')) is int}
    result={}
    with factory() as db:
        for hit in hits.get('sources',[]):
            aid=hit['attraction_id']
            if aid in result or aid not in by_id:continue
            contribution=db.get(TouristContribution,(hit.get('provenance') or {}).get('contribution_id'))
            if not contribution or contribution.status!='approved':continue
            from app.models.user import User
            author=db.get(User,contribution.user_id)
            if not author or author.status!='active':continue
            ident='img-'+uuid4().hex
            # Immutable citation snapshots preserve the exact attribution used
            # by a saved guide even after a newer photo is uploaded.
            photo=dict(id=ident,city=city,name=by_id[aid]['name'],kind='tourist_photo',provider='tourist_upload',
                url=f'/api/community/contributions/{contribution.id}/image',source_url=f'/api/community/contributions/{contribution.id}',
                author=author.username,contribution_id=contribution.id,caption=contribution.content.get('caption',''),
                taken_on=contribution.taken_on.isoformat() if contribution.taken_on else None,
                fetched_at=contribution.updated_at.isoformat(),citation_id=hit['citation'])
            db.add(ToolScenicEvidence(id=ident,city=city,facts=photo,evidence={'kind':'photo','source':'tourist_upload'}))
            db.flush()
            result[aid]=photo
        db.commit()
    return result


def validate_photo(db, stop, city):
    from app.agents.provider import AgentError
    photo=stop.get('photo')
    if not photo:
        return None
    if not isinstance(photo,dict):
        raise AgentError('景点图片来源格式不正确')
    saved=db.get(ToolScenicEvidence,photo.get('id',''))
    if (not saved or saved.evidence.get('kind')!='photo' or saved.city!=city or saved.facts!=photo
            or photo.get('name')!=stop.get('name') or photo.get('url')!=stop.get('image')):
        raise AgentError('景点图片与检索来源不匹配，未保存攻略')
    return photo
