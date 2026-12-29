from datetime import UTC, datetime
from collections import Counter
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy import select, or_, func
from sqlalchemy.orm import Session
from app.db.session import get_db
from app.models.user import User
from app.models.destination import Destination
from app.models.attraction import Attraction
from app.models.access import GuideDocument, PersonalData, SystemSetting
from app.rbac import require, current_user, permissions, audit
from app.schemas.access import GuideInput, PersonalInput, PersonalAction
from app.services.capitals import destination_area
from app.services.geography import city_reference
from app.services.destination_catalog import ready_cities, ready_destination_ids, validate_guide_catalog
from app.services.city_photos import city_photo_fields, schedule_city_photo
from app.services.guide_refresh import guide_available_after_refresh
from app.api.v1.access_admin import get_or_404, document_json, commit
from app.api.v1.access_resources import attraction_json
from app.services.attraction_media import cover_fields

router = APIRouter(prefix="/api", tags=["travel"])


@router.get("/public/planning-cities")
def planning_cities(q: str = Query(default="", max_length=100), db: Session = Depends(get_db)):
    keyword = q.strip().casefold()
    return sorted(city for city in ready_cities(db) if keyword in city.casefold())


@router.get("/public/destinations")
async def public_destinations(request: Request, q: str = Query(default="", max_length=100), db: Session = Depends(get_db)):
    query = select(Destination).where(Destination.id.in_(ready_destination_ids(db)))
    if q.strip():
        query = query.where(or_(Destination.name.contains(q.strip(), autoescape=True), Destination.city.contains(q.strip(), autoescape=True)))
    # One canonical guide store drives both catalog and dashboard totals.
    heat = Counter()
    for city, count in db.execute(select(GuideDocument.region, func.count()).group_by(GuideDocument.region)):
        heat[city_reference(city)['name']] += count
    rows = [{"id": d.id, "name": d.name, "city": d.city, "description": d.description,
             "province": d.province, "country": d.country, "area": destination_area(d.city, d.province),
             "heat": heat.get(city_reference(d.city)['name'], 0), "longitude": city_reference(d.city)['longitude'],
             "latitude": city_reference(d.city)['latitude'], **city_photo_fields(request, d.city)}
            for d in db.scalars(query.order_by(Destination.id).limit(500))]
    for row in rows:
        if not row['image_url']:
            schedule_city_photo(request, row['city'])
    return rows


@router.get("/public/attractions")
def public_attractions(q: str = Query(default="", max_length=100), db: Session = Depends(get_db)):
    query = select(Attraction, Destination).join(Destination).where(Destination.id.in_(ready_destination_ids(db)), Attraction.managed_by_id.is_not(None))
    if q.strip():
        query = query.where(or_(Attraction.name.contains(q.strip(), autoescape=True), Destination.city.contains(q.strip(), autoescape=True)))
    return [dict({k: v for k, v in attraction_json(a, d).items() if k != 'managed_by_id'},
                 **cover_fields(a.id, a.cover_image, 'detail'))
            for a, d in db.execute(query.order_by(Attraction.id))]


@router.get("/public/local-contents")
def public_contents(q: str = Query(default="", max_length=100), db: Session = Depends(get_db)):
    from app.services.public_content_feed import public_contents as read_contents
    return read_contents(db, q)


@router.get("/public/guides")
def public_guides(q: str = Query(default="", max_length=100), db: Session = Depends(get_db)):
    query = select(GuideDocument).where(GuideDocument.status == "published", GuideDocument.region.in_(ready_cities(db)))
    if q.strip():
        query = query.where(or_(GuideDocument.title.contains(q.strip(), autoescape=True), GuideDocument.region.contains(q.strip(), autoescape=True)))
    rows=[]
    for document in db.scalars(query.order_by(GuideDocument.id.desc()).limit(200)):
        available,payload=guide_available_after_refresh(db,document,document.payload)
        if available:
            rows.append({"id":document.id,"title":document.title,"region":document.region,"payload":payload})
    return rows


@router.get("/plans")
def plans(user=Depends(require("plan.own")), db: Session = Depends(get_db)):
    rows=[]
    for document in db.scalars(select(GuideDocument).where(GuideDocument.owner_id == user.id).order_by(GuideDocument.updated_at.desc())):
        available,payload=guide_available_after_refresh(db,document,document.payload)
        if available:
            from copy import copy
            refreshed=copy(document);refreshed.payload=payload
            rows.append(document_json(db,refreshed))
    return rows


@router.get("/plans/{document_id}")
def get_plan(document_id: int, user=Depends(current_user), db: Session = Depends(get_db)):
    doc = get_or_404(db, GuideDocument, document_id)
    if not (doc.owner_id == user.id and "plan.own" in permissions(user)):
        raise HTTPException(403, "只能访问自己的行程")
    available,payload=guide_available_after_refresh(db,doc,doc.payload)
    if not available:
        raise HTTPException(409, '此历史攻略的目的地或景点尚未开放，请由地区管理员完善系统资料后再打开')
    from app.services.guide_covers import cover_options
    from copy import copy
    refreshed=copy(doc);refreshed.payload=payload
    return {**document_json(db, refreshed),'cover_choices':cover_options(db,payload,doc.owner_id)}


@router.post("/plans", status_code=201)
def create_plan(data: GuideInput, user=Depends(require("plan.own")), db: Session = Depends(get_db)):
    payload = validate_guide_catalog(db, data.payload)
    from app.services.guide_covers import validate_cover_selection
    validate_cover_selection(db,payload,user.id)
    doc = GuideDocument(owner_id=user.id, title=payload["title"], region=payload["requirements"]["destination"], payload=payload)
    db.add(doc)
    audit(db, user, "plan_save", doc.title)
    commit(db)
    return document_json(db, doc)


@router.put("/plans/{document_id}")
def update_plan(document_id: int, data: GuideInput, user=Depends(current_user), db: Session = Depends(get_db)):
    doc = get_or_404(db, GuideDocument, document_id)
    owner = doc.owner_id == user.id and "plan.own" in permissions(user)
    if not owner:
        raise HTTPException(403, "只能编辑自己的行程")
    data.payload = validate_guide_catalog(db, data.payload)
    from app.services.guide_covers import validate_cover_selection
    validate_cover_selection(db,data.payload,user.id)
    region = data.payload['requirements']['destination']
    doc.title, doc.region, doc.payload = data.payload["title"], region, data.payload
    doc.status, doc.review_note, doc.updated_at = "draft", "", datetime.now(UTC)
    audit(db, user, "plan_edit", f"guide:{doc.id}")
    commit(db)
    return document_json(db, doc)


@router.delete("/plans/{document_id}")
def delete_plan(document_id: int, user=Depends(require("plan.own")), db: Session = Depends(get_db)):
    from app.services.deletion_service import request_delete
    result = request_delete(db, user, 'guides', document_id, own=True)
    commit(db)
    return result


@router.post("/plans/{document_id}/submit")
def submit(document_id: int, user=Depends(require("plan.own")), db: Session = Depends(get_db)):
    doc = get_or_404(db, GuideDocument, document_id)
    if doc.owner_id != user.id:
        raise HTTPException(403, "只能提交自己的攻略")
    if doc.status not in ("draft", "rejected"):
        raise HTTPException(409, "攻略已提交或已发布")
    doc.payload = validate_guide_catalog(db, doc.payload)
    doc.status, doc.review_note, doc.updated_at = "pending", "", datetime.now(UTC)
    audit(db, user, "plan_submit", f"guide:{doc.id}")
    commit(db)
    return document_json(db, doc)


@router.get("/personal")
def personal(user=Depends(require("personal.manage")), db: Session = Depends(get_db)):
    row = db.get(PersonalData, user.id)
    return {"favorites": row.favorites, "recent": row.recent} if row else {"favorites": [], "recent": []}


@router.put("/personal")
def update_personal(data: PersonalInput, user=Depends(require("personal.manage")), db: Session = Depends(get_db)):
    db.scalar(select(User.id).where(User.id == user.id).with_for_update())
    row = db.get(PersonalData, user.id)
    if not row:
        row = PersonalData(user_id=user.id)
        db.add(row)
    row.favorites, row.recent = data.favorites, data.recent
    audit(db, user, "personal_update", f"user:{user.id}")
    commit(db)
    return data


def personal_item(db, key, user):
    kind, _, raw_id = key.partition(':')
    if kind not in ('destination', 'attraction', 'guide') or not raw_id.isascii() or not raw_id.isdecimal() or len(raw_id) > 19:
        return None
    try:
        item_id = int(raw_id)
    except ValueError:
        return None
    if not 0 < item_id <= 2**63-1:
        return None
    if kind == 'destination':
        row = db.get(Destination, item_id)
        if row and row.id in ready_destination_ids(db):
            return dict(key=key, kind=kind, id=row.id, title=row.name, city=row.city, description=row.description, province=row.province)
    if kind == 'attraction':
        row = db.get(Attraction, item_id)
        if row:
            dest = db.get(Destination, row.destination_id)
            if not dest or dest.id not in ready_destination_ids(db) or row.managed_by_id is None:
                return None
            return dict(key=key, kind=kind, title=row.name, **{k: v for k, v in attraction_json(row, dest).items() if k != 'managed_by_id'})
    if kind == 'guide':
        row = db.get(GuideDocument, item_id)
        if row and (row.status == 'published' or row.owner_id == user.id):
            available,payload=guide_available_after_refresh(db,row,row.payload)
            if available:
                return dict(key=key, kind=kind, id=row.id, title=row.title, city=row.region, description='公开旅行攻略' if row.status == 'published' else '我的旅行攻略', payload=payload, status=row.status)
    return None


@router.get('/personal/items')
def personal_items(user=Depends(require('personal.manage')), db: Session = Depends(get_db)):
    row = db.get(PersonalData, user.id)
    def resolve(keys):
        return [personal_item(db, key, user) or dict(key=key, kind='unavailable', title='内容已不可用', city='', description='可取消收藏') for key in keys]
    return {'favorites': resolve(row.favorites or []), 'recent': resolve(row.recent or [])} if row else {'favorites': [], 'recent': []}


@router.post('/personal/actions')
def personal_action(data: PersonalAction, user=Depends(require('personal.manage')), db: Session = Depends(get_db)):
    # Serialize per account, including the first write when no PersonalData row exists.
    db.scalar(select(User).where(User.id == user.id).with_for_update())
    if data.action in ('favorite', 'view') and not personal_item(db, data.key, user):
        raise HTTPException(404, '旅游内容不存在或无权访问')
    row = db.get(PersonalData, user.id)
    if not row:
        row = PersonalData(user_id=user.id, favorites=[], recent=[])
        db.add(row)
    if data.action == 'favorite':
        keys = list(row.favorites or [])
        if data.key not in keys:
            if len(keys) >= 100:
                raise HTTPException(422, '最多收藏 100 项，请先整理已有收藏')
            keys.append(data.key)
        row.favorites = keys
    elif data.action == 'unfavorite':
        row.favorites = [key for key in (row.favorites or []) if key != data.key]
    elif data.action == 'remove_recent':
        row.recent = [key for key in (row.recent or []) if key != data.key]
    elif data.action == 'clear_recent':
        row.recent = []
    else:
        row.recent = [data.key, *[key for key in (row.recent or []) if key != data.key]][:20]
    audit(db, user, 'personal_' + data.action, data.key)
    from app.services.tourism_events import personal_behavior
    personal_behavior(db, user, data.key, data.action)
    commit(db)
    return {'favorites': row.favorites, 'recent': row.recent}


@router.get("/generation-policy")
def policy(user=Depends(require("plan.generate")), db: Session = Depends(get_db)):
    row = db.get(SystemSetting, "general")
    return {"enabled": row.value.get("generation_enabled", True), "max_days": row.value.get("max_days", 14)} if row else {"enabled": True, "max_days": 14}
