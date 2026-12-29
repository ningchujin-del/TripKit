"""Scoped user supplements, reviewed publication and independent image indexing."""
from datetime import UTC, datetime, timedelta
import json
from fastapi import HTTPException
from sqlalchemy import delete, func, select
from app.models.access import GuideDocument
from app.models.attraction import Attraction
from app.models.destination import Destination
from app.models.knowledge import KnowledgeChunk, KnowledgeImage, KnowledgeSource
from app.models.tourist_contribution import TouristContribution
from app.models.user import User
from app.rbac import audit, permissions, region_for
from app.services.destination_catalog import guide_available, require_ready_city
from app.services.knowledge_service import fingerprint


def moderator(db,user,city):
    return bool(user and 'review.manage' in permissions(user) and
                ('scope.all' in permissions(user) or region_for(db,user)==city))


def scenic(db,ident):
    pair=db.execute(select(Attraction,Destination).join(Destination).where(
        Attraction.id==ident,Attraction.managed_by_id.is_not(None))).first()
    if not pair:
        raise HTTPException(404,'景点不存在')
    require_ready_city(db,pair[1].city)
    return pair


def guide(db,ident,user=None):
    row=db.get(GuideDocument,ident)
    own=bool(row and user and row.owner_id==user.id and 'plan.own' in permissions(user))
    if not row or (row.status!='published' and not own and not moderator(db,user,row.region)):
        raise HTTPException(404,'攻略不存在或尚未公开')
    if not guide_available(db,row):
        raise HTTPException(409,'攻略的目的地或景点当前不可用')
    return row


def admit(db,user):
    db.scalar(select(User.id).where(User.id==user.id).with_for_update())
    count=db.scalar(select(func.count()).select_from(TouristContribution).where(
        TouristContribution.user_id==user.id,TouristContribution.created_at>=datetime.now(UTC)-timedelta(minutes=1)))
    if count>=10:
        raise HTTPException(429,'提交太频繁，请稍后再试')


def serialize(db,row,user=None):
    author=db.get(User,row.user_id)
    image=db.scalar(select(KnowledgeImage).where(KnowledgeImage.source_id==row.knowledge_source_id)) if row.knowledge_source_id else None
    attraction=db.get(Attraction,row.attraction_id) if row.attraction_id else None
    return dict(id=row.id,kind=row.kind,user_id=row.user_id,author=author.username if author else '游客',
        guide_id=row.guide_id,attraction_id=row.attraction_id,attraction_name=attraction.name if attraction else '',
        city=row.city,title=row.title,content=row.content,taken_on=row.taken_on,status=row.status,
        review_note=row.review_note,created_at=row.created_at,updated_at=row.updated_at,
        image_url=f'/api/community/contributions/{row.id}/image' if row.kind=='photo' else '',
        source_url=f'/api/community/contributions/{row.id}',
        index_status=image.status if image else 'pending_review' if row.status=='pending' else 'unindexed',
        can_edit=bool(user and row.user_id==user.id and row.status not in ('deleted','replaced')),
        can_review=bool(row.status=='pending' and user and row.user_id!=user.id and moderator(db,user,row.city)))


def disable_index(db,row):
    if row.knowledge_source_id:
        source=db.scalar(select(KnowledgeSource).where(KnowledgeSource.id==row.knowledge_source_id).with_for_update())
        if source:
            source.active=False;source.status='disabled';source.revision+=1
            db.execute(delete(KnowledgeChunk).where(KnowledgeChunk.source_id==source.id))
            db.execute(delete(KnowledgeImage).where(KnowledgeImage.source_id==source.id))


def publish_photo(db,row):
    attraction,destination=scenic(db,row.attraction_id)
    if destination.city!=row.city:
        raise HTTPException(409,'景点所属城市已变化，请重新提交')
    author=db.get(User,row.user_id)
    context=json.dumps(dict(kind='tourist_photo',contribution_id=row.id,attraction_id=attraction.id,
        name=attraction.name,city=row.city,author=author.username,caption=row.content.get('caption',''),
        taken_on=row.taken_on.isoformat() if row.taken_on else None,
        notice='游客自述实拍及说明，仅作图片参考，不作为门票、开放时间或景点身份依据'),ensure_ascii=False)
    source=KnowledgeSource(source_key=f'tourist_photo:{row.id}',region=row.city,title=attraction.name+' · 游客实拍',
        kind='tourist_photo',created_by_id=row.user_id,content=context,content_hash=fingerprint(context),
        facts={'attraction_id':attraction.id,'contribution_id':row.id,'city':row.city},
        provenance={'kind':'tourist_photo','contribution_id':row.id,'author_id':row.user_id,'author':author.username},status='pending')
    db.add(source);db.flush();row.knowledge_source_id=source.id
    db.add(KnowledgeImage(source_id=source.id,ordinal=0,context=context,data=row.image_data,mime=row.mime,
        digest=row.digest,width=row.width,height=row.height,revision=source.revision,status='pending'))
    if row.replaces_id:
        previous=db.scalar(select(TouristContribution).where(TouristContribution.id==row.replaces_id).with_for_update())
        if not previous or previous.user_id!=row.user_id or previous.attraction_id!=row.attraction_id or previous.status in ('deleted','replaced'):
            raise HTTPException(409,'原照片状态已变化，请重新上传')
        # Older guides keep their original image URL. New retrievals use only
        # the new approved version, with no destructive overwrite of old bytes.
        previous.status='replaced';disable_index(db,previous)


def review(db,user,ident,data):
    row=db.scalar(select(TouristContribution).where(TouristContribution.id==ident).with_for_update())
    if not row or not moderator(db,user,row.city):
        raise HTTPException(403,'没有审核此补充内容的权限')
    if row.user_id==user.id:
        raise HTTPException(403,'不能审核自己提交的内容')
    if row.status!='pending':
        raise HTTPException(409,'此内容已处理，请刷新列表')
    author=db.get(User,row.user_id)
    if not author or author.status!='active':
        raise HTTPException(409,'提交者账号已停用')
    if data.decision=='approved':
        if row.kind=='photo':publish_photo(db,row)
        else:
            doc=guide(db,row.guide_id,user)
            if row.content.get('day') and row.content['day']>len(doc.payload.get('days',[])):
                raise HTTPException(409,'攻略天数已变化，请重新补充')
    row.status=data.decision;row.review_note=data.note;row.reviewer_id=user.id;row.updated_at=datetime.now(UTC)
    audit(db,user,'tourist_contribution_'+data.decision,f'contribution:{row.id}')
    db.commit()
    return serialize(db,row,user)
