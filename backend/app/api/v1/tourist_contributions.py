from datetime import UTC, date, datetime
import io
from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.responses import Response
from sqlalchemy import or_, select
from sqlalchemy.orm import Session
from PIL import Image, UnidentifiedImageError
from app.api.v1.community import optional_user
from app.db.session import get_db
from app.models.tourist_contribution import TouristContribution
from app.models.user import User
from app.rbac import audit, permissions, region_for, require
from app.schemas.tourist_contribution import ContributionDecision, FoodContributionInput
from app.services import tourist_contributions as service
from app.services.knowledge_media import normalized_image

router=APIRouter(tags=['tourist contributions'])


def visible(query,user):
    return query.where(or_(TouristContribution.status=='approved',
        (TouristContribution.user_id==user.id)&TouristContribution.status.not_in(['deleted','replaced']) if user else False))


@router.get('/api/community/guides/{guide_id}/food')
def food(guide_id:int,user=Depends(optional_user),db:Session=Depends(get_db)):
    service.guide(db,guide_id,user)
    rows=db.scalars(visible(select(TouristContribution).join(User,TouristContribution.user_id==User.id).where(
        TouristContribution.kind=='food',TouristContribution.guide_id==guide_id,User.status=='active'),user)
        .order_by(TouristContribution.id.desc()).limit(100))
    return [service.serialize(db,row,user) for row in rows]


@router.post('/api/community/guides/{guide_id}/food',status_code=201)
def add_food(guide_id:int,data:FoodContributionInput,user=Depends(require('community.interact')),db:Session=Depends(get_db)):
    doc=service.guide(db,guide_id,user)
    if data.day and data.day>len(doc.payload.get('days',[])):
        raise HTTPException(422,'所选日期超出攻略天数')
    service.admit(db,user)
    row=TouristContribution(kind='food',user_id=user.id,guide_id=doc.id,city=doc.region,
        title=data.restaurant_name,content=data.model_dump(mode='json'),status='pending')
    db.add(row);db.flush();audit(db,user,'tourist_food_submit',f'contribution:{row.id}');db.commit()
    return service.serialize(db,row,user)


@router.put('/api/community/contributions/{ident}/food')
def edit_food(ident:int,data:FoodContributionInput,user=Depends(require('community.interact')),db:Session=Depends(get_db)):
    row=db.scalar(select(TouristContribution).where(TouristContribution.id==ident).with_for_update())
    if not row or row.kind!='food' or row.user_id!=user.id or row.status=='deleted':
        raise HTTPException(403,'只能修改自己的餐饮补充')
    doc=service.guide(db,row.guide_id,user)
    if data.day and data.day>len(doc.payload.get('days',[])):
        raise HTTPException(422,'所选日期超出攻略天数')
    row.content=data.model_dump(mode='json');row.title=data.restaurant_name
    row.status='pending';row.revision+=1;row.review_note='';row.reviewer_id=None;row.updated_at=datetime.now(UTC)
    audit(db,user,'tourist_food_edit',f'contribution:{row.id}');db.commit()
    return service.serialize(db,row,user)


@router.get('/api/community/attractions/{attraction_id}/photos')
def photos(attraction_id:int,user=Depends(optional_user),db:Session=Depends(get_db)):
    service.scenic(db,attraction_id)
    rows=db.scalars(visible(select(TouristContribution).join(User,TouristContribution.user_id==User.id).where(
        TouristContribution.kind=='photo',TouristContribution.attraction_id==attraction_id,User.status=='active'),user)
        .order_by(TouristContribution.id.desc()).limit(60))
    return [service.serialize(db,row,user) for row in rows]


@router.post('/api/community/attractions/{attraction_id}/photos',status_code=201)
async def upload_photo(attraction_id:int,file:UploadFile=File(...),caption:str=Form('',max_length=1000),
        taken_on:date|None=Form(None),replaces_id:int|None=Form(None),
        user=Depends(require('community.interact')),db:Session=Depends(get_db)):
    attraction,destination=service.scenic(db,attraction_id)
    if taken_on and taken_on>date.today():raise HTTPException(422,'拍摄日期不能晚于今天')
    raw=await file.read(5*1024*1024+1)
    if len(raw)>5*1024*1024:raise HTTPException(422,'照片不能超过5MB')
    try:
        with Image.open(io.BytesIO(raw)) as original:
            if original.format not in ('JPEG','PNG','WEBP'):raise ValueError()
        image=normalized_image(raw)
        if image is None:raise ValueError()
    except (ValueError,OSError,UnidentifiedImageError,Image.DecompressionBombError,Image.DecompressionBombWarning):
        raise HTTPException(422,'请上传有效的PNG、JPEG或WebP照片，边长至少48像素且不超过1600万像素') from None
    service.admit(db,user)
    if replaces_id:
        previous=db.get(TouristContribution,replaces_id)
        if not previous or previous.user_id!=user.id or previous.attraction_id!=attraction_id or previous.kind!='photo' or previous.status in ('deleted','replaced'):
            raise HTTPException(403,'只能更新自己上传的同一景点照片')
        if db.scalar(select(TouristContribution.id).where(TouristContribution.replaces_id==replaces_id,TouristContribution.status=='pending')):
            raise HTTPException(409,'这张照片已有待审核的更新')
    if db.scalar(select(TouristContribution.id).where(TouristContribution.user_id==user.id,
            TouristContribution.attraction_id==attraction_id,TouristContribution.digest==image.digest,
            TouristContribution.status.in_(['pending','approved']))):
        raise HTTPException(409,'你已经上传过这张照片')
    row=TouristContribution(kind='photo',user_id=user.id,attraction_id=attraction_id,city=destination.city,
        title=attraction.name,content={'caption':caption.strip()},taken_on=taken_on,replaces_id=replaces_id,
        image_data=image.data,mime=image.mime,digest=image.digest,width=image.width,height=image.height,status='pending')
    db.add(row);db.flush();audit(db,user,'tourist_photo_submit',f'contribution:{row.id}');db.commit()
    return service.serialize(db,row,user)


def readable(db,ident,user):
    row=db.get(TouristContribution,ident)
    author=db.get(User,row.user_id) if row else None
    if not row or row.status=='deleted' or not author or author.status!='active':raise HTTPException(404,'补充内容不存在')
    if row.kind=='photo':service.scenic(db,row.attraction_id)
    else:service.guide(db,row.guide_id,user)
    if row.status not in ('approved','replaced') and not (user and (row.user_id==user.id or service.moderator(db,user,row.city))):
        raise HTTPException(404,'内容尚未公开')
    return row


@router.get('/api/community/contributions/{ident}')
def detail(ident:int,user=Depends(optional_user),db:Session=Depends(get_db)):
    return service.serialize(db,readable(db,ident,user),user)


@router.get('/api/community/contributions/{ident}/image')
def image(ident:int,user=Depends(optional_user),db:Session=Depends(get_db)):
    row=readable(db,ident,user)
    if row.kind!='photo' or not row.image_data:raise HTTPException(404,'照片不存在')
    return Response(row.image_data,media_type=row.mime,headers={'Cache-Control':'private, no-store',
        'X-Content-Type-Options':'nosniff','Content-Disposition':f'inline; filename="tourist-{ident}.jpg"'})


@router.delete('/api/community/contributions/{ident}')
def remove(ident:int,request:Request,user=Depends(require('community.interact')),db:Session=Depends(get_db)):
    row=db.scalar(select(TouristContribution).where(TouristContribution.id==ident).with_for_update())
    if not row or row.user_id!=user.id:raise HTTPException(403,'只能删除自己提交的内容')
    city=row.city
    service.disable_index(db,row)
    db.delete(row)
    audit(db,user,'tourist_contribution_delete',f'contribution:{row.id}');db.commit()
    if city:
        from app.services.city_photos import invalidate_city_photos, invalidate_showcase
        from app.models.destination import Destination
        region_ids=db.scalars(select(Destination.id).where(Destination.city==city)).all()
        invalidate_city_photos(request.app, [city])
        invalidate_showcase(request.app, region_ids)
    return {'deleted':True}


@router.get('/api/admin/contributions')
def reviews(status:str=Query('pending',pattern='^(pending|approved|rejected|all)$'),
        user=Depends(require('review.manage')),db:Session=Depends(get_db)):
    query=select(TouristContribution).where(TouristContribution.status!='deleted')
    if status!='all':query=query.where(TouristContribution.status==status)
    if 'scope.all' not in permissions(user):query=query.where(TouristContribution.city==(region_for(db,user) or '__none__'))
    return [service.serialize(db,r,user) for r in db.scalars(query.order_by(TouristContribution.id.desc()).limit(200))]


@router.post('/api/admin/contributions/{ident}/review')
def review(ident:int,data:ContributionDecision,user=Depends(require('review.manage')),db:Session=Depends(get_db)):
    return service.review(db,user,ident,data)


@router.post('/api/admin/contributions/{ident}/reindex')
def reindex(ident:int,user=Depends(require('review.manage')),db:Session=Depends(get_db)):
    row=db.scalar(select(TouristContribution).where(TouristContribution.id==ident).with_for_update())
    if not row or not service.moderator(db,user,row.city):raise HTTPException(403,'没有此内容的管理权限')
    if row.kind!='photo' or row.status!='approved':raise HTTPException(409,'只能重新索引已通过的照片')
    from app.services.knowledge_service import invalidate
    from app.models.knowledge import KnowledgeSource
    source=db.scalar(select(KnowledgeSource).where(KnowledgeSource.id==row.knowledge_source_id).with_for_update())
    if not source:raise HTTPException(404,'图片来源不存在')
    invalidate(db,source);audit(db,user,'tourist_photo_reindex',f'contribution:{row.id}');db.commit()
    return service.serialize(db,row,user)
