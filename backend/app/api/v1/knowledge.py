"""Local tourism knowledge management. The server derives the operator's city."""
from uuid import uuid4
from typing import Literal
from fastapi import APIRouter, Depends, File, Form, HTTPException, Response, UploadFile
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import delete, func, select, text
from sqlalchemy.orm import Session, sessionmaker
from starlette.concurrency import run_in_threadpool
from app.api.v1.access_resources import attraction_reader, regional_resource_user, scoped
from app.db.session import get_db
from app.models.knowledge import KnowledgeSource, KnowledgeChunk, KnowledgeImage
from app.rbac import audit, check_region, permissions, region_for
from app.services.embeddings import EmbeddingProvider, EmbeddingError
from app.services.knowledge_service import fingerprint, invalidate, retrieve, source_json
from app.services.knowledge_text import MAX_TEXT, MAX_UPLOAD, clean_text
from app.services.knowledge_media import parse_document_with_images, store_images, image_json
from app.services.visual_embeddings import VisualEmbeddingProvider

router = APIRouter(prefix='/api/admin/knowledge', tags=['tourism knowledge'])


class TextInput(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)
    title: str = Field(min_length=1, max_length=200)
    content: str = Field(min_length=1, max_length=MAX_TEXT)
    active: bool = True


class UpdateInput(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)
    title: str | None = Field(default=None, min_length=1, max_length=200)
    content: str | None = Field(default=None, min_length=1, max_length=MAX_TEXT)
    active: bool | None = None


class SearchInput(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)
    question: str = Field(min_length=1, max_length=2000)
    city: str = Field(default='', max_length=100)
    top_k: int = Field(default=6, ge=1, le=20)


def source(db, user, ident):
    row = db.scalar(select(KnowledgeSource).where(KnowledgeSource.id == ident).with_for_update())
    if not row:
        raise HTTPException(404, '资料不存在')
    check_region(db, user, row.region)
    return row


@router.get('')
def sources(user=Depends(attraction_reader), db: Session = Depends(get_db)):
    query = scoped(db, user, select(KnowledgeSource), KnowledgeSource.region)
    return [source_json(row) for row in db.scalars(query.order_by(KnowledgeSource.updated_at.desc()))]


@router.get('/status')
def status(user=Depends(attraction_reader), db: Session = Depends(get_db)):
    provider = EmbeddingProvider()
    visual = VisualEmbeddingProvider()
    vector_version = None
    if db.bind.dialect.name == 'postgresql':
        vector_version = db.scalar(text("SELECT extversion FROM pg_extension WHERE extname='vector'"))
    query = scoped(db, user, select(KnowledgeSource.status, func.count()).group_by(KnowledgeSource.status), KnowledgeSource.region)
    return dict(database=db.bind.dialect.name, vector_version=vector_version,
        embedding_configured=provider.configured, model=provider.config.embedding_model,
        dimensions=provider.config.embedding_dimensions, rag_enabled=provider.config.rag_enabled,
        counts=dict(db.execute(query).all()), top_k=provider.config.rag_top_k,
        visual_embedding_configured=visual.configured, visual_model=visual.config.vl_embedding_model,
        visual_dimensions=visual.config.vl_embedding_dimensions,
        visual_enabled=visual.config.vl_embedding_enabled)


@router.post('', status_code=201)
def create(data: TextInput, user=Depends(regional_resource_user), db: Session = Depends(get_db)):
    value = clean_text(data.content)
    if not value:
        raise HTTPException(422, '清洗后没有可用正文')
    row = KnowledgeSource(source_key=f'text:{uuid4()}', region=region_for(db, user), title=data.title,
        kind='text', content=value, content_hash=fingerprint(value), created_by_id=user.id,
        active=data.active, status='pending' if data.active else 'disabled')
    db.add(row)
    audit(db, user, 'knowledge_create', data.title)
    db.commit()
    return source_json(row)


@router.post('/upload', status_code=201)
async def upload(file: UploadFile = File(...), title: str = Form('', max_length=200), active: Literal['true', 'false'] | None = Form(None),
                 user=Depends(regional_resource_user), db: Session = Depends(get_db)):
    # FastAPI treats absent boolean form fields as unchecked HTML checkboxes.
    # Read explicit strings so an omitted API option keeps its documented default.
    active = active != 'false'
    city, uid = region_for(db, user), user.id
    filename = (file.filename or '').replace('\\', '/').rsplit('/', 1)[-1][:255]
    try:
        data = await file.read(MAX_UPLOAD + 1)
    finally:
        await file.close()
    try:
        parsed = await run_in_threadpool(parse_document_with_images, filename, data)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None
    value = parsed.content
    row = KnowledgeSource(source_key=f'document:{uuid4()}', region=city, title=title.strip() or filename[:200],
        kind='document', filename=filename, content=value, content_hash=fingerprint(value),
        created_by_id=uid, active=active, status='pending' if active else 'disabled')
    db.add(row)
    store_images(db, row, parsed.images)
    if not active:
        for image in db.scalars(select(KnowledgeImage).where(KnowledgeImage.source_id == row.id)):
            image.status = 'disabled'
    audit(db, user, 'knowledge_upload', filename)
    db.commit()
    return source_json(row)


@router.post('/search')
async def search(data: SearchInput, user=Depends(attraction_reader), db: Session = Depends(get_db)):
    city = data.city if 'scope.all' in permissions(user) else region_for(db, user)
    if not city:
        raise HTTPException(422, '请选择查询城市')
    check_region(db, user, city)
    factory = sessionmaker(bind=db.get_bind())
    db.rollback()
    try:
        return await retrieve(factory, city, data.question, top_k=data.top_k)
    except EmbeddingError as exc:
        raise HTTPException(503, str(exc)) from None


@router.get('/{ident}')
def detail(ident: int, user=Depends(attraction_reader), db: Session = Depends(get_db)):
    row = source(db, user, ident)
    return dict(source_json(row), content=row.content,
        images=[image_json(image) for image in db.scalars(select(KnowledgeImage)
            .where(KnowledgeImage.source_id == ident).order_by(KnowledgeImage.ordinal))])


@router.get('/{ident}/images/{image_id}')
def image_content(ident: int, image_id: int, user=Depends(attraction_reader), db: Session = Depends(get_db)):
    source(db, user, ident)
    image = db.scalar(select(KnowledgeImage).where(KnowledgeImage.source_id == ident, KnowledgeImage.id == image_id))
    if not image:
        raise HTTPException(404, '图片不存在')
    return Response(image.data, media_type=image.mime, headers={'Cache-Control': 'private, no-store', 'X-Content-Type-Options': 'nosniff'})


@router.put('/{ident}')
def update(ident: int, data: UpdateInput, user=Depends(regional_resource_user), db: Session = Depends(get_db)):
    row = source(db, user, ident)
    if row.kind == 'attraction' and (data.title is not None or data.content is not None):
        raise HTTPException(422, '景点资料请在景点管理中编辑，保存后自动重新索引')
    if data.content is not None:
        value = clean_text(data.content)
        if not value:
            raise HTTPException(422, '清洗后没有可用正文')
        row.content, row.content_hash = value, fingerprint(value)
        if row.kind == 'collection' and row.import_attractions:
            row.import_status = 'pending'
    if data.title is not None:
        row.title = data.title
    if data.active is not None:
        row.active = data.active
    invalidate(db, row)
    audit(db, user, 'knowledge_update', f'knowledge:{ident}')
    db.commit()
    return source_json(row)


@router.post('/{ident}/reindex')
def reindex(ident: int, user=Depends(regional_resource_user), db: Session = Depends(get_db)):
    row = source(db, user, ident)
    if not row.active:
        raise HTTPException(422, '请先启用资料')
    invalidate(db, row)
    audit(db, user, 'knowledge_reindex', f'knowledge:{ident}')
    db.commit()
    return source_json(row)


@router.delete('/{ident}', status_code=204)
def remove(ident: int, user=Depends(regional_resource_user), db: Session = Depends(get_db)):
    row = source(db, user, ident)
    if row.kind == 'attraction':
        raise HTTPException(422, '景点资料可停用；删除景点请前往景点管理')
    db.execute(delete(KnowledgeChunk).where(KnowledgeChunk.source_id == ident))
    db.execute(delete(KnowledgeImage).where(KnowledgeImage.source_id == ident))
    db.delete(row)
    audit(db, user, 'knowledge_delete', f'knowledge:{ident}')
    db.commit()
