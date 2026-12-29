"""The database is the sole authority for destinations and attraction identity.

Readiness requires an active scoped regional operator and a locally maintained
attraction. External discovery cannot open a city or masquerade as local records.
"""
from copy import deepcopy
from fastapi import HTTPException
from sqlalchemy import select
from app.models.access import UserScope
from app.models.user import User
from app.models.role import Role
from app.models.permission import Permission
from app.models.destination import Destination
from app.models.attraction import Attraction
from app.rbac import permissions, region_for


def regional_operators(db):
    query = select(UserScope.region).join(User, User.id == UserScope.user_id).where(
        User.status == 'active', UserScope.region != '',
        User.roles.any(Role.code == 'tourism_admin'),
        ~User.roles.any(Role.permissions.any(Permission.code == 'scope.all')),
        User.roles.any(Role.permissions.any(Permission.code == 'destination.manage')),
        User.roles.any(Role.permissions.any(Permission.code == 'attraction.manage')))
    return set(db.scalars(query))


def require_regional_operator(db, user, city):
    if (not city or user.status != 'active' or 'tourism_admin' not in user.role_codes
            or 'scope.all' in permissions(user) or region_for(db, user) != city
            or not {'destination.manage', 'attraction.manage'} <= permissions(user)):
        raise HTTPException(403, '目的地与景点须由该城市已授权的地区管理员创建和维护；系统管理员负责分配管辖城市')


def ready_destination_ids(db):
    cities = regional_operators(db)
    return set(db.scalars(select(Destination.id).where(
        Destination.country == '中国', Destination.city.in_(cities),
        Destination.attractions.any(Attraction.managed_by_id.is_not(None)))))


def ready_cities(db):
    return set(db.scalars(select(Destination.city).where(
        Destination.id.in_(ready_destination_ids(db))).distinct()))


def destination_status(db, destination, operators=None, ready_ids=None):
    operators = regional_operators(db) if operators is None else operators
    ready_ids = ready_destination_ids(db) if ready_ids is None else ready_ids
    if destination.city not in operators:
        return '未开放：需分配有效的地区管理员'
    if destination.id not in ready_ids:
        return '未开放：请先创建至少一个景点'
    return '已开放规划'


def require_ready_city(db, value):
    # Normalize only the Chinese city suffix, never synthesize a catalog entry.
    name = (value or '').strip().removesuffix('市')
    cities = ready_cities(db)
    match = next((city for city in cities if city.removesuffix('市') == name), None)
    if not match:
        raise HTTPException(422, '该城市尚未开放：需要有效的地区管理员，并至少创建一个景点')
    return match


def planning_attractions(db, city):
    ids = ready_destination_ids(db)
    query = select(Attraction).join(Destination).where(
        Destination.id.in_(ids), Destination.city == city,
        Attraction.managed_by_id.is_not(None)).order_by(Attraction.id)
    return list(db.scalars(query))


def catalog_snapshot(db, city):
    city = require_ready_city(db, city)
    from app.services.knowledge_facts import attraction_facts, facts_content
    from app.services.knowledge_service import fingerprint
    return [dict(id=f'db-{a.id}', attraction_id=a.id, name=a.name,
                 address=a.address or '', ticket_cny=float(a.ticket_price or 0),
                 ticket_price_known=a.ticket_price is not None,
                 longitude=a.longitude, latitude=a.latitude,
                 image_url=a.cover_image or '',
                 image_source='/api/admin/attractions' if a.cover_image else '',
                 image_kind='admin_cover' if a.cover_image else 'illustration',
                 facts_fingerprint=fingerprint(facts_content(attraction_facts(a, a.destination))))
            for a in planning_attractions(db, city)]


def match_attraction(rows, stop):
    if 'name' in stop and not isinstance(stop['name'], str):
        raise HTTPException(422, '景点名称格式无效，请从系统景点列表选择')
    raw_id = stop.get('attractionId', stop.get('attraction_id'))
    if raw_id is not None:
        row = next((a for a in rows if str(a.id) == str(raw_id).removeprefix('db-')), None)
        if not row or stop.get('name', row.name).strip() != row.name.strip():
            raise HTTPException(422, '行程景点编号与名称不匹配，或不属于该目的地的系统景点')
        return row
    matches = [a for a in rows if a.name.strip() == str(stop.get('name', '')).strip()]
    if len(matches) != 1:
        raise HTTPException(422, '行程包含未在本系统维护的景点，请从目的地景点列表重新选择')
    return matches[0]


def validate_guide_catalog(db, value, attraction_ids=None):
    payload = deepcopy(value)
    city = require_ready_city(db, payload.get('requirements', {}).get('destination'))
    payload['requirements']['destination'] = city
    rows = planning_attractions(db, city)
    used = set()
    external_used = set()
    for day in payload.get('days', []):
        stops = day.get('stops', [])
        if not isinstance(stops, list) or any(not isinstance(s, dict) for s in stops):
            raise HTTPException(422, '每日景点必须为有效的系统景点列表')
        for stop in stops:
            if stop.get('photo'):
                from app.services.scenic_photos import validate_photo
                from app.agents.provider import AgentError
                try:
                    validate_photo(db, stop, city)
                except AgentError as error:
                    raise HTTPException(422,f"景点「{str(stop.get('name') or '名称待核实')[:80]}」：图片来源{str(error)}") from None
            if str(stop.get('attractionId', '')).startswith('ext-'):
                from app.services.tool_scenic_evidence import validate_tool_stop
                from app.agents.provider import AgentError
                try:
                    canonical = validate_tool_stop(db, stop, city, payload.get('knowledgeSources', []))
                except AgentError as error:
                    raise HTTPException(422, str(error)) from None
                external_used.add(canonical['id'])
                stop.update(location=canonical['location'], locationSource='amap_mcp', poiId=canonical['poi_id'])
                continue
            try:
                row = match_attraction(rows, stop)
            except HTTPException:
                name = str(stop.get('name') or '名称待核实')[:80]
                if not stop.get('attractionId'):
                    reason = '缺少有效的系统景点编号'
                else:
                    reason = '景点编号不存在、未维护，或与景点名称不匹配'
                raise HTTPException(422, f'景点「{name}」：{reason}。请从目的地景点列表重新选择。') from None
            used.add(row.id)
            stop.update(attractionId=row.id, name=row.name, address=row.address or '')
            for key in ('location', 'poiId', 'locationSource'):
                stop.pop(key, None)
            if row.longitude is not None and row.latitude is not None:
                stop.update(location=[row.longitude, row.latitude], locationSource='database')
            if row.cover_image and (not stop.get('image') or stop.get('imageKind') == 'illustration') and not stop.get('photo'):
                stop.update(image=row.cover_image,imageKind='source_photo',imageSource='regional_database')
    # Map snapshots are presentation data, never evidence granting POI identity.
    # Restore their authoritative geometry only after every attraction is checked.
    from app.services.guide_maps import restore_map
    for day in payload.get('days',[]):
        saved = restore_map(db,day.get('mapData'),day.get('stops',[]),city)
        day.pop('mapData',None)
        if saved is not None:
            day['mapData'] = saved
    saved = restore_map(db,payload.get('mapData'),[s for d in payload.get('days',[]) for s in d.get('stops',[])],city)
    payload.pop('mapData',None)
    if saved is not None:
        payload['mapData'] = saved
    selected = attraction_ids if attraction_ids is not None else payload.get('attraction_ids', [])
    if not isinstance(selected, list) or any(type(id_) is not int for id_ in selected):
        raise HTTPException(422, '请选择有效的系统景点编号')
    allowed = {a.id for a in rows}
    if not set(selected) <= allowed:
        raise HTTPException(422, '关联景点不存在、未维护或不属于所选目的地')
    used.update(selected)
    if not used and not external_used:
        raise HTTPException(422, '攻略至少需要一个本地景点或具有服务端核验来源的实时景点')
    payload['attraction_ids'] = sorted(used)
    payload['catalog_source'] = 'regional_database_and_live_tools' if external_used else 'regional_database'
    return payload


def guide_available(db, document):
    try:
        validate_guide_catalog(db, document.payload)
        return True
    except (HTTPException, TypeError, AttributeError, KeyError):
        return False
