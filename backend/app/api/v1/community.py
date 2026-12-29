from datetime import UTC, datetime, timedelta
import hashlib
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy import select, func
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from app.db.session import get_db
from app.models.user import User
from app.models.access import GuideDocument, PersonalData
from app.models.community import DestinationSearch, GuideProfile, GuideView, GuideLike, GuideComment
from app.rbac import require, current_user, bearer, permissions, region_for, audit, as_utc
from app.schemas.community import SearchInput, LikeInput, CommentInput, UploadInput
from app.services.community_service import hot_destinations, matching_cities, guide_summaries
from app.services.city_photos import city_photo_fields, schedule_city_photo
from app.services.guide_refresh import guide_available_after_refresh, refresh_stops
from starlette.concurrency import run_in_threadpool
from app.api.v1.access_admin import document_json, commit
from app.services.destination_catalog import ready_cities, require_ready_city, validate_guide_catalog

router=APIRouter(prefix='/api',tags=['travel community'])


def optional_user(credentials=Depends(bearer), db:Session=Depends(get_db)):
    return current_user(credentials,db) if credentials else None


def visitor(request,user=None):
    identity=f'user:{user.id}' if user else f'guest:{request.client.host if request.client else "unknown"}:{request.headers.get("user-agent", "")[:300]}'
    return hashlib.sha256(identity.encode()).hexdigest()


def bucket(now):
    return str(int(now.timestamp())//1800)


def published(db,id_,lock=False):
    query=select(GuideDocument).where(GuideDocument.id==id_,GuideDocument.status=='published',GuideDocument.region.in_(ready_cities(db)))
    doc=db.scalar(query.with_for_update() if lock else query)
    if not doc or not guide_available_after_refresh(db, doc, doc.payload)[0]:
        raise HTTPException(404,'攻略尚未公开或已下架')
    return doc


@router.get('/public/destinations/hot')
async def destinations_hot(request:Request,db:Session=Depends(get_db)):
    result = await run_in_threadpool(hot_destinations, db)
    for item in result['items']:
        item.update(city_photo_fields(request, item['city']))
        if not item['image_url']:
            schedule_city_photo(request, item['city'])
    return result


@router.post('/public/destination-searches')
def search_event(data:SearchInput,request:Request,user=Depends(optional_user),db:Session=Depends(get_db)):
    now=datetime.now(UTC)
    cities=matching_cities(db,data.query)
    added=0
    for city in cities:
        try:
            with db.begin_nested():
                db.add(DestinationSearch(city=city,visitor=visitor(request,user),bucket=bucket(now),created_at=now))
                db.flush()
            added+=1
        except IntegrityError:
            pass
    commit(db)
    return dict(matched_cities=len(cities),recorded=added,**hot_destinations(db))


@router.get('/community/guides')
def guides(q:str=Query('',max_length=100),source:str=Query('all',pattern='^(all|agent|upload|manual)$'),sort:str=Query('hot',pattern='^(hot|latest)$'),offset:int=Query(0,ge=0),limit:int=Query(24,ge=1,le=60),db:Session=Depends(get_db)):
    documents=list(db.scalars(select(GuideDocument).where(GuideDocument.status=='published', GuideDocument.region.in_(ready_cities(db)))))
    from copy import copy
    refreshed_documents=[]
    for document in documents:
        available,payload=guide_available_after_refresh(db,document,document.payload)
        if available:
            refreshed=copy(document);refreshed.payload=payload;refreshed_documents.append(refreshed)
    rows=guide_summaries(db,refreshed_documents)
    term=q.strip().casefold()
    rows=[row for row in rows if (source=='all' or row['source']==source) and (not term or any(term in str(row[k]).casefold() for k in ('title','city','excerpt','author')))]
    rows.sort(key=lambda r:(r['hot_score'],r['updated_at'],r['id']) if sort=='hot' else (r['updated_at'],r['id']),reverse=True)
    return dict(items=rows[offset:offset+limit],total=len(rows),definition='热度 = 有效浏览 + 点赞×3 + 可见评论×2 + 当前收藏×4；同一访客同一攻略 30 分钟内浏览去重。')


@router.get('/community/guides/{guide_id}')
def guide(guide_id:int,db:Session=Depends(get_db)):
    doc=published(db,guide_id)
    from copy import copy
    payload=refresh_stops(db,doc.payload)
    refreshed=copy(doc);refreshed.payload=payload
    return dict(**guide_summaries(db,[refreshed])[0],payload=payload)


@router.get('/community/guides/{guide_id}/me')
def interaction(guide_id:int,user=Depends(require('personal.manage')),db:Session=Depends(get_db)):
    published(db,guide_id)
    personal=db.get(PersonalData,user.id)
    return dict(liked=db.get(GuideLike,(guide_id,user.id)) is not None,favorited=bool(personal and 'guide:'+str(guide_id) in (personal.favorites or [])))


@router.post('/community/guides/{guide_id}/views')
def view(guide_id:int,request:Request,user=Depends(optional_user),db:Session=Depends(get_db)):
    doc=published(db,guide_id)
    try:
        with db.begin_nested():
            now=datetime.now(UTC)
            db.add(GuideView(guide_id=guide_id,visitor=visitor(request,user),bucket=bucket(now),created_at=now))
            db.flush()
    except IntegrityError:
        pass
    commit(db)
    return guide_summaries(db,[doc])[0]['metrics']


@router.put('/community/guides/{guide_id}/like')
def like(guide_id:int,data:LikeInput,user=Depends(require('community.interact')),db:Session=Depends(get_db)):
    doc=published(db,guide_id,True)
    db.scalar(select(User).where(User.id==user.id).with_for_update())
    row=db.get(GuideLike,(guide_id,user.id))
    if data.liked and not row:
        try:
            with db.begin_nested():
                db.add(GuideLike(guide_id=guide_id,user_id=user.id))
                db.flush()
        except IntegrityError:
            pass
    if not data.liked and row:
        db.delete(row)
    audit(db,user,'guide_like' if data.liked else 'guide_unlike',f'guide:{guide_id}')
    commit(db)
    return dict(liked=data.liked,metrics=guide_summaries(db,[doc])[0]['metrics'])


@router.get('/community/guides/{guide_id}/comments')
def comments(guide_id:int,offset:int=Query(0,ge=0),limit:int=Query(20,ge=1,le=50),user=Depends(optional_user),db:Session=Depends(get_db)):
    doc=published(db,guide_id)
    query=select(GuideComment).where(GuideComment.guide_id==guide_id,GuideComment.status=='visible')
    total=db.scalar(select(func.count()).select_from(query.subquery()))
    rows=list(db.scalars(query.order_by(GuideComment.created_at.desc(),GuideComment.id.desc()).offset(offset).limit(limit)))
    users={u.id:u.username for u in db.scalars(select(User).where(User.id.in_({c.user_id for c in rows})))}
    moderation=bool(user and 'review.manage' in permissions(user) and ('scope.all' in permissions(user) or region_for(db,user)==doc.region))
    return dict(total=total,items=[dict(id=c.id,user_id=c.user_id,body=c.body,author=users.get(c.user_id,'旅行者'),created_at=as_utc(c.created_at).isoformat(),can_delete=bool(user and (c.user_id==user.id or moderation))) for c in rows])


@router.post('/community/guides/{guide_id}/comments',status_code=201)
def add_comment(guide_id:int,data:CommentInput,user=Depends(require('community.interact')),db:Session=Depends(get_db)):
    published(db,guide_id,True)
    db.scalar(select(User).where(User.id==user.id).with_for_update())
    recent=db.scalar(select(func.count()).select_from(GuideComment).where(GuideComment.user_id==user.id,GuideComment.created_at>=datetime.now(UTC)-timedelta(minutes=1)))
    if recent>=5:
        raise HTTPException(429,'评论太频繁，请稍后再试')
    row=GuideComment(guide_id=guide_id,user_id=user.id,body=data.body)
    db.add(row)
    audit(db,user,'guide_comment',f'guide:{guide_id}')
    commit(db)
    return dict(id=row.id,body=row.body)


@router.delete('/community/comments/{comment_id}')
def delete_comment(comment_id:int,user=Depends(current_user),db:Session=Depends(get_db)):
    from app.services.deletion_service import request_delete
    row = db.get(GuideComment, comment_id)
    own = bool(row and row.user_id == user.id and 'community.interact' in permissions(user))
    result = request_delete(db, user, 'comments', comment_id, reason='删除不适宜的攻略评论', own=own)
    commit(db)
    return result



def upload_payload(db,data):
    data.city = require_ready_city(db, data.city)
    payload=dict(data.payload or {})
    payload['format']='article' if data.payload is None or payload.get('format')=='article' else 'itinerary'
    payload.update(title=data.title,article=data.body,source='upload')
    payload['requirements']={**payload.get('requirements',{}),'destination':data.city}
    payload.setdefault('days',[{'title':'旅行分享','stops':[]}])
    return validate_guide_catalog(db, payload, attraction_ids=data.attraction_ids or None)


@router.post('/community/uploads',status_code=201)
def upload(data:UploadInput,user=Depends(require('community.upload')),db:Session=Depends(get_db)):
    payload=upload_payload(db,data)
    doc=GuideDocument(owner_id=user.id,title=data.title,region=data.city,payload=payload,status='draft')
    db.add(doc)
    db.flush()
    db.add(GuideProfile(guide_id=doc.id,source='upload',filename=data.filename))
    audit(db,user,'guide_upload',f'guide:{doc.id}')
    commit(db)
    return document_json(db,doc)


@router.put('/community/uploads/{guide_id}')
def edit_upload(guide_id:int,data:UploadInput,user=Depends(require('community.upload')),db:Session=Depends(get_db)):
    doc=db.get(GuideDocument,guide_id)
    profile=db.get(GuideProfile,guide_id)
    if not doc or doc.owner_id!=user.id or not profile:
        raise HTTPException(403,'只能编辑自己上传的攻略')
    payload=upload_payload(db,data)
    doc.payload,doc.title,doc.region=payload,data.title,data.city
    doc.status,doc.review_note,doc.updated_at='draft','',datetime.now(UTC)
    profile.filename=data.filename
    audit(db,user,'guide_upload_edit',f'guide:{doc.id}')
    commit(db)
    return document_json(db,doc)


@router.get('/community/uploads/{guide_id}')
def own_upload(guide_id:int,user=Depends(require('community.upload')),db:Session=Depends(get_db)):
    doc=db.get(GuideDocument,guide_id)
    profile=db.get(GuideProfile,guide_id)
    if not doc or doc.owner_id!=user.id or not profile:
        raise HTTPException(403,'只能读取自己上传的攻略原文')
    available,payload=guide_available_after_refresh(db,doc,doc.payload)
    if not available:
        raise HTTPException(409,'此历史攻略的目的地或景点尚未开放，请由地区管理员完善系统资料后再打开')
    from copy import copy
    refreshed=copy(doc);refreshed.payload=payload
    return dict(**document_json(db,refreshed),filename=profile.filename)


@router.get('/community/mine')
def mine(user=Depends(require('plan.own')),db:Session=Depends(get_db)):
    docs=list(db.scalars(select(GuideDocument).where(GuideDocument.owner_id==user.id).order_by(GuideDocument.updated_at.desc())))
    notes={d.id:d.review_note for d in docs}
    return [dict(**row,review_note=notes[row['id']]) for row in guide_summaries(db,docs)]
