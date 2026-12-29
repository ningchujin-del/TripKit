"""Region-scoped tourism resources. Every read and write checks database permissions."""
from collections import Counter
from datetime import UTC, datetime, timedelta
from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import func, select
from sqlalchemy.orm import Session
from app.db.session import get_db
from app.models.attraction import Attraction
from app.models.destination import Destination
from app.models.tourism_behavior import TourismBehavior
from app.models.access import LocalContent, PersonalData, UserScope
from app.models.user import User, RefreshToken
from app.models.role import Role
from app.rbac import require, permissions, region_for, check_region, audit, user_json, check_account_scope
from app.schemas.access import AttractionInput, AttractionLocationInput, LocalContentInput, CityAssignment, CityInput
from app.models.region import CityRegion
from app.services.regions import region_tree, get_city, city_json, PROVINCES, CAPITAL_PLATES
from app.services.capitals import destination_area
from app.api.v1.access_admin import get_or_404, commit

router = APIRouter(prefix="/api/admin", tags=["regional resources"])
public_router = APIRouter(prefix='/api/public', tags=['province and city catalog'])


@public_router.get('/regions')
def public_regions(db: Session = Depends(get_db)):
    return region_tree(db)


@router.get('/regions')
def regions(user=Depends(require('public.read')), db: Session = Depends(get_db)):
    return region_tree(db, None if 'scope.all' in permissions(user) else (region_for(db, user) or '__none__'))


def validate_city_input(data):
    if data.province not in PROVINCES:
        raise HTTPException(422, '请选择有效的省级行政区')
    import re
    index = PROVINCES.index(data.province)
    expected = CAPITAL_PLATES[index]
    if index < 31:
        if not re.fullmatch(re.escape(expected[0]) + '[A-Z]', data.plate_prefix):
            raise HTTPException(422, '城市编号需与省份一致，例如广东省广州填写粤A')
    elif data.plate_prefix != expected:
        raise HTTPException(422, f'该地区使用城市编号 {expected}')


@router.post('/cities', status_code=201)
def create_city(data: CityInput, user=Depends(require('region.manage')), db: Session = Depends(get_db)):
    if not any(r.code == 'super_admin' for r in user.roles):
        raise HTTPException(403, '只有系统管理员可以新增城市')
    validate_city_input(data)
    if db.scalar(select(CityRegion.id).where(CityRegion.city == data.city)):
        raise HTTPException(409, '城市已存在，请直接使用或编辑城市编号')
    row = CityRegion(**data.model_dump())
    db.add(row)
    audit(db, user, 'city_create', f'{data.province}/{data.city}')
    commit(db)
    return city_json(row)


@router.put('/cities/{city_id}')
def update_city(city_id: int, data: CityInput, user=Depends(require('region.manage')), db: Session = Depends(get_db)):
    if not any(r.code == 'super_admin' for r in user.roles):
        raise HTTPException(403, '只有系统管理员可以维护城市')
    row = get_or_404(db, CityRegion, city_id)
    validate_city_input(data)
    if row.city != data.city or row.province != data.province:
        raise HTTPException(422, '城市名称及省份不可直接更改，请新增城市以保留既有授权')
    row.plate_prefix = data.plate_prefix
    audit(db, user, 'city_prefix_update', f'city:{row.id}')
    commit(db)
    return city_json(row)


def city_options(db):
    return [dict(city_json(row), area=destination_area(row.city, row.province))
            for row in db.scalars(select(CityRegion).order_by(CityRegion.province, CityRegion.city))]


@router.get('/cities')
def cities(user=Depends(require('region.manage')), db: Session = Depends(get_db)):
    from app.services.destination_catalog import regional_operators, ready_destination_ids
    operators, ready = regional_operators(db), ready_destination_ids(db)
    admins = list(db.execute(select(User, UserScope.region).join(UserScope).where(
        User.status == 'active', User.roles.any(Role.code == 'tourism_admin'))))
    destinations = list(db.scalars(select(Destination)))
    return [dict(row, regional_admins=[{'id':u.id,'username':u.username} for u,city in admins
                                      if city==row['city'] and city in operators],
                 destination_count=sum(d.city==row['city'] for d in destinations),
                 open_destinations=sum(d.city==row['city'] and d.id in ready for d in destinations))
            for row in city_options(db)]


@router.get('/regional-admins')
def regional_admins(user=Depends(require('region.manage')), db: Session = Depends(get_db)):
    query = select(User).join(User.roles).where(Role.code == 'tourism_admin', User.status != 'deleted').order_by(User.id)
    return [user_json(db, row) for row in db.scalars(query).unique()]


@router.put('/regional-admins/{user_id}/city')
def assign_city(user_id: int, data: CityAssignment, user=Depends(require('region.manage')), db: Session = Depends(get_db)):
    target = db.scalar(select(User).where(User.id == user_id).with_for_update())
    if not target or target.status == 'deleted' or not any(r.code == 'tourism_admin' for r in target.roles):
        raise HTTPException(404, '地区管理员账号不存在')
    check_account_scope(db, user, target)
    check_region(db, user, data.city)
    if data.city not in {r['city'] for r in city_options(db)}:
        raise HTTPException(422, '请选择已存在的管辖城市')
    if not permissions(target) <= permissions(user):
        raise HTTPException(403, '不能修改超出自身权限的账号')
    old = region_for(db, target)
    if old == data.city:
        return user_json(db, target)
    scope = db.get(UserScope, target.id)
    if scope:
        scope.region = data.city
    else:
        db.add(UserScope(user_id=target.id, region=data.city))
    for session in db.scalars(select(RefreshToken).where(RefreshToken.user_id == user_id, RefreshToken.revoked_at.is_(None))):
        session.revoked_at = datetime.now(UTC)
    audit(db, user, 'regional_city_change', f'user:{user_id};{old or "未分配"}->{data.city}')
    commit(db)
    return user_json(db, target)


def scoped(db, user, query, column):
    return query if "scope.all" in permissions(user) else query.where(column == (region_for(db, user) or "__none__"))


def attraction_json(a, destination, knowledge=None):
    provenance = knowledge.provenance or {} if knowledge else {}
    sources = provenance.get('sources', []) if provenance.get('kind') == 'agent_collection' else []
    return {"id": a.id, "category": a.category, "level": a.level, "coordinate_system": a.coordinate_system, "destination_id": a.destination_id, "destination_name": destination.name,
            "city": destination.city, "province": destination.province or '', "name": a.name, "address": a.address or "", "latitude": a.latitude,
            "longitude": a.longitude, "poi_id": a.poi_id, "ticket_price": float(a.ticket_price or 0), "ticket_price_known": a.ticket_price is not None, "managed_by_id": a.managed_by_id,
            "description": a.description or '', "opening_hours": a.opening_hours or '',
            "contact_phone": a.contact_phone or '', "cover_image": a.cover_image or '',
            "data_sources": [{key:s.get(key) for key in ('provider','url','fetched_at','fields')} for s in sources],
            "image_source": provenance.get('photo', {}).get('source_url', ''),
            "image_kind": provenance.get('photo', {}).get('kind', ''),
            "collected_at": provenance.get('collected_at', ''),
            "knowledge_source_id": knowledge.id if knowledge else None,
            "index_status": knowledge.status if knowledge else 'unindexed',
            "index_error": knowledge.error if knowledge else ''}


def regional_resource_user(user=Depends(require('attraction.manage')), db: Session = Depends(get_db)):
    from app.services.destination_catalog import require_regional_operator
    require_regional_operator(db, user, region_for(db, user))
    return user


def attraction_reader(user=Depends(require('attraction.manage')), db: Session = Depends(get_db)):
    if 'super_admin' in user.role_codes and 'scope.all' in permissions(user):
        return user
    return regional_resource_user(user, db)


@router.get("/attractions")
def attractions(user=Depends(attraction_reader), db: Session = Depends(get_db)):
    query = scoped(db, user, select(Attraction, Destination).join(Destination), Destination.city)
    resources = list(db.execute(query.order_by(Attraction.id)))
    ids = {a.managed_by_id for a, _ in resources if a.managed_by_id}
    managers = dict(db.execute(select(User.id, User.username).where(User.id.in_(ids))).all())
    from app.models.knowledge import KnowledgeSource
    sources = {k.attraction_id:k for k in db.scalars(select(KnowledgeSource).where(KnowledgeSource.attraction_id.in_([a.id for a,_ in resources])))}
    return [dict(attraction_json(a, d, sources.get(a.id)), managed_by_name=managers.get(a.managed_by_id, '')) for a, d in resources]


@router.get("/destination-options")
def destination_options(user=Depends(regional_resource_user), db: Session = Depends(get_db)):
    query = scoped(db, user, select(Destination), Destination.city)
    query = query.where(Destination.created_by_id.is_not(None), Destination.country == '中国')
    return [{"id": d.id, "name": d.name, "city": d.city, "province": d.province or ''} for d in db.scalars(query)]


@router.post('/attraction-location')
async def attraction_location(data: AttractionLocationInput, user=Depends(regional_resource_user), db: Session = Depends(get_db)):
    from app.agents.tools.admin_location_mcp import AdminLocationTool
    from app.core.config import settings
    city = region_for(db, user)
    db.rollback()  # 请求地图服务前释放数据库事务。
    return await AdminLocationTool(settings).locate(city, data.name, data.address)


@router.post("/attractions", status_code=201)
def create_attraction(data: AttractionInput, request: Request, user=Depends(require("attraction.manage")), db: Session = Depends(get_db)):
    from app.services.destination_catalog import require_regional_operator
    require_regional_operator(db, user, region_for(db, user))
    # Serialize city writes across regional accounts, including the first destination.
    lock_attraction_city(db, user)
    dest = get_or_404(db, Destination, data.destination_id) if data.destination_id else local_attraction_destination(db, user)
    require_regional_operator(db, user, dest.city)
    if dest.created_by_id is None or dest.country != '中国':
        raise HTTPException(422, '请先由地区管理员创建目的地，再维护该目的地下的景点')
    check_region(db, user, dest.city)
    from app.services.attraction_identity import add_attraction, duplicate_message
    row, existing = add_attraction(db, dest, user.id, data.model_dump(exclude={'destination_id'}))
    if existing:
        raise HTTPException(409, duplicate_message(existing))
    audit(db, user, "attraction_create", data.name)
    from app.services.knowledge_service import queue_attraction
    knowledge = queue_attraction(db, row, dest)
    commit(db)
    from app.services.city_photos import invalidate_city_photos, invalidate_showcase
    invalidate_city_photos(request.app, [dest.city])
    invalidate_showcase(request.app, [dest.id])
    return attraction_json(row, dest, knowledge)


def lock_attraction_city(db, user):
    city = region_for(db, user)
    row = db.scalar(select(CityRegion).where(CityRegion.city == city).with_for_update())
    if not row:
        raise HTTPException(422, '管辖城市未配置，请联系系统管理员')


def local_attraction_destination(db, user):
    """Create a city destination only as part of an explicit regional POI write."""
    city = region_for(db, user)
    destination = db.scalar(select(Destination).where(
        Destination.city == city, Destination.country == '中国', Destination.created_by_id.is_not(None)
    ).order_by((Destination.name == city).desc(), Destination.id))
    if destination:
        return destination
    region = get_city(db, city)
    destination = Destination(name=city, city=city, province=region.province, country='中国',
                              description='', created_by_id=user.id)
    db.add(destination)
    db.flush()
    audit(db, user, 'destination_create', f'destination:{destination.id};景点管理初始化')
    return destination


def check_attraction_name(db, city, name, excluding=None, poi_id=None):
    from app.services.attraction_identity import find_existing, duplicate_message
    existing = find_existing(db, city, name, poi_id, excluding=excluding)
    if existing:
        raise HTTPException(409, duplicate_message(existing))


@router.put("/attractions/{attraction_id}")
def update_attraction(attraction_id: int, data: AttractionInput, request: Request, user=Depends(require("attraction.manage")), db: Session = Depends(get_db)):
    from app.services.destination_catalog import require_regional_operator
    row = get_or_404(db, Attraction, attraction_id)
    old = get_or_404(db, Destination, row.destination_id)
    check_region(db, user, old.city)
    require_regional_operator(db, user, old.city)
    lock_attraction_city(db, user)
    dest = (get_or_404(db, Destination, data.destination_id) if data.destination_id else
            old if old.created_by_id is not None and old.country == '中国' else local_attraction_destination(db, user))
    check_region(db, user, dest.city)
    require_regional_operator(db, user, dest.city)
    if dest.created_by_id is None or dest.country != '中国' or old.city != dest.city:
        raise HTTPException(422, '景点须属于地区管理员创建的同城目的地')
    old_cover = row.cover_image or ''
    values = data.model_dump()
    if 'poi_id' not in data.model_fields_set and (data.longitude, data.latitude) == (row.longitude, row.latitude):
        values['poi_id'] = row.poi_id
    check_attraction_name(db, dest.city, data.name, excluding=row.id, poi_id=values['poi_id'])
    for key, value in {**values, 'destination_id': dest.id}.items():
        setattr(row, key, value)
    row.managed_by_id = user.id
    audit(db, user, "attraction_update", f"attraction:{row.id}")
    from app.services.knowledge_service import queue_attraction
    from sqlalchemy.exc import IntegrityError
    from app.services.attraction_identity import is_identity_conflict
    try:
        knowledge = queue_attraction(db, row, dest)
        if old_cover != (row.cover_image or ''):
            from app.services.knowledge_service import invalidate_images
            invalidate_images(db, knowledge)
        commit(db)
    except IntegrityError as error:
        db.rollback()
        if is_identity_conflict(error):
            raise HTTPException(409, '本市已有该景点，请修改已有记录，不能与其他景点重复') from None
        raise
    from app.services.city_photos import invalidate_city_photos, invalidate_showcase
    invalidate_city_photos(request.app, [dest.city])
    invalidate_showcase(request.app, [dest.id])
    return attraction_json(row, dest, knowledge)


@router.get("/local-contents")
def contents(user=Depends(require("local_content.manage")), db: Session = Depends(get_db)):
    query = scoped(db, user, select(LocalContent), LocalContent.region)
    return [{"id": c.id, "region": c.region, "kind": c.kind, "title": c.title, "body": c.body,
             "published": c.published, "updated_at": c.updated_at} for c in db.scalars(query.order_by(LocalContent.updated_at.desc()))]


@router.post("/local-contents", status_code=201)
def create_content(data: LocalContentInput, user=Depends(require("local_content.manage")), db: Session = Depends(get_db)):
    get_city(db, data.region)
    check_region(db, user, data.region)
    row = LocalContent(**data.model_dump())
    db.add(row)
    audit(db, user, "local_content_create", data.title)
    commit(db)
    return {"id": row.id}


@router.put("/local-contents/{content_id}")
def update_content(content_id: int, data: LocalContentInput, user=Depends(require("local_content.manage")), db: Session = Depends(get_db)):
    get_city(db, data.region)
    row = get_or_404(db, LocalContent, content_id)
    check_region(db, user, row.region)
    check_region(db, user, data.region)
    for key, value in data.model_dump().items():
        setattr(row, key, value)
    row.updated_at = datetime.now(UTC)
    audit(db, user, "local_content_update", f"local_content:{row.id}")
    commit(db)
    return {"id": row.id}


@router.get("/attraction-stats")
def attraction_stats(user=Depends(require("stats.read")), db: Session = Depends(get_db)):
    query = scoped(db, user, select(Attraction.id, Attraction.name, Destination.city).join(Destination), Destination.city)
    resources = list(db.execute(query))
    if not resources:
        return []
    keys = {f'attraction:{row.id}' for row in resources}
    # Current membership, not lifetime favorite events (unfavorite must reduce it).
    favorites = Counter(key for items in db.scalars(select(PersonalData.favorites))
                        for key in set(items or []) if key in keys)
    now = datetime.now(UTC)
    # PersonalData.recent is an editable, 20-item navigation list without timestamps.
    # Only dated view observations can establish a real rolling 30-day audience.
    views = select(TourismBehavior.spot_id, func.count(func.distinct(TourismBehavior.user_id))).where(
        TourismBehavior.spot_id.in_(query.with_only_columns(Attraction.id)),
        TourismBehavior.action_type == 'view', TourismBehavior.user_id.is_not(None),
        TourismBehavior.created_at >= now - timedelta(days=30), TourismBehavior.created_at <= now,
    ).group_by(TourismBehavior.spot_id)
    visitors = dict(db.execute(views).all())
    result = []
    for row in resources:
        key = f"attraction:{row.id}"
        result.append({"id": row.id, "name": row.name, "city": row.city,
                       "favorites": favorites[key],
                       "recent_visitors": visitors.get(row.id, 0)})
    return sorted(result, key=lambda r: (-(r["favorites"] + r["recent_visitors"]), r["id"]))
