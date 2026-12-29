"""Regional-admin-only collection jobs. City and owner are never client fields."""
from fastapi import APIRouter,Depends,HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session
from app.db.session import get_db
from app.api.v1.access_resources import regional_resource_user,lock_attraction_city
from app.agents.schemas.scenic_collection import CollectionRequest
from app.models.knowledge import KnowledgeSource,KnowledgeImage
from app.rbac import region_for,audit
from app.services.scenic_collection import collection_json
from app.services.knowledge_service import fingerprint
from app.services.embeddings import EmbeddingProvider
from app.services.visual_embeddings import VisualEmbeddingProvider
from app.core.config import settings

router=APIRouter(prefix='/api/admin/attractions/collection',tags=['scenic collection agent'])


def owned(db,user,ident):
    row=db.get(KnowledgeSource,ident)
    if not row or row.kind!='collection':raise HTTPException(404,'采集任务不存在')
    if row.created_by_id!=user.id or row.region!=region_for(db,user):raise HTTPException(403,'不能访问其他账号或城市的采集任务')
    return row


@router.post('',status_code=202)
def start(data:CollectionRequest,user=Depends(regional_resource_user),db:Session=Depends(get_db)):
    if not settings.rag_enabled or not EmbeddingProvider().configured or not VisualEmbeddingProvider().configured:
        raise HTTPException(503,'文字或图片向量服务未启用或尚未配置，暂不能启动采集入库')
    lock_attraction_city(db,user)
    key=f'collection:{user.id}:{data.request_id}'
    row=db.scalar(select(KnowledgeSource).where(KnowledgeSource.source_key==key))
    if row:
        if row.content!=data.instruction or row.provenance.get('max_attractions')!=data.max_attractions:
            raise HTTPException(409,'相同请求编号不能用于不同采集需求')
        return collection_json(db,owned(db,user,row.id))
    active=db.scalar(select(KnowledgeSource).where(KnowledgeSource.kind=='collection',KnowledgeSource.created_by_id==user.id,
        KnowledgeSource.region==region_for(db,user),KnowledgeSource.status.in_(['pending','processing'])))
    if active:raise HTTPException(409,'已有采集任务正在执行，请先查看当前任务进度')
    row=KnowledgeSource(source_key=key,region=region_for(db,user),title='景点采集 · '+data.instruction[:160],
        kind='collection',content=data.instruction,content_hash=fingerprint(data.instruction),created_by_id=user.id,
        import_attractions=True,import_status='pending',provenance={'kind':'agent_collection_job','max_attractions':data.max_attractions},
        import_report={'phase':'pending','message':'任务已提交，等待采集 Agent 执行','created':[],'events':[]})
    db.add(row);audit(db,user,'attraction_collection_start',data.instruction[:100]);db.commit()
    return collection_json(db,row)


@router.get('/latest')
def latest(user=Depends(regional_resource_user),db:Session=Depends(get_db)):
    row=db.scalar(select(KnowledgeSource).where(KnowledgeSource.kind=='collection',KnowledgeSource.created_by_id==user.id,
        KnowledgeSource.region==region_for(db,user)).order_by(KnowledgeSource.id.desc()).limit(1))
    return collection_json(db,row) if row else None


@router.get('/{ident}')
def status(ident:int,user=Depends(regional_resource_user),db:Session=Depends(get_db)):
    return collection_json(db,owned(db,user,ident))


@router.post('/{ident}/retry')
def retry(ident:int,user=Depends(regional_resource_user),db:Session=Depends(get_db)):
    row=owned(db,user,ident)
    if row.status=='failed':
        row.status='pending';row.import_status='pending';row.error=''
    else:
        ids=[r['id'] for r in (row.import_report or {}).get('created',[])]
        children=list(db.scalars(select(KnowledgeSource).where(KnowledgeSource.attraction_id.in_(ids))))
        for child in children:
            if child.status=='failed':child.status='pending';child.error=''
        for image in db.scalars(select(KnowledgeImage).where(KnowledgeImage.source_id.in_([c.id for c in children]),KnowledgeImage.status=='failed')):
            image.status='pending';image.error=''
    audit(db,user,'attraction_collection_retry',str(ident));db.commit()
    return collection_json(db,row)
