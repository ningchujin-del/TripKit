"""Administrative tourism analytics and tightly validated public observations."""
import asyncio
import hashlib
import json
from datetime import date, timedelta
from typing import Literal
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import select, func
from sqlalchemy.orm import Session
from app.db.session import get_db
from app.rbac import require, permissions, region_for, as_utc
from app.models.attraction import Attraction
from app.models.destination import Destination
from app.models.tourism_behavior import TourismBehavior
from app.api.v1.community import optional_user
from app.services.destination_catalog import ready_destination_ids
from app.services.heatmap_service import heatmap, overview, cached, spot_conditions
from app.services.tourism_events import record_behavior

router = APIRouter(tags=['tourism heatmap'])


@router.get('/api/public/heatmap')
def public_heatmap(days: int = Query(14, ge=7, le=30),
                   dimension: Literal['city', 'province', 'scenic', 'grid'] = 'scenic',
                   zoom: float = Query(12, ge=2, le=20), db: Session = Depends(get_db)):
    from datetime import datetime
    from zoneinfo import ZoneInfo
    if days not in (7,14,30):
        raise HTTPException(422, '统计周期仅支持7、14或30天')
    today = datetime.now(ZoneInfo('Asia/Shanghai')).date()
    # Match the homepage's calendar-day selector. Share scoring with admin,
    # but include only the same open catalog already visible to public visitors.
    f = dict(dimension=dimension, timeRange='custom', startDate=(today-timedelta(days=days-1)).isoformat(),
             endDate=today.isoformat(), zoom=round(zoom,1), minHeat=0, maxHeat=1e12,
             region='', category='', _destination_ids=sorted(ready_destination_ids(db)))
    result = cached(db, None, f, 'public-heat', lambda: heatmap(db, None, f))
    return {'code': 200, 'data': result}


@router.get('/api/public/heatmap/regions')
def public_region_heatmap(days: int = Query(14, ge=7, le=30),
                          dimension: Literal['province','city'] = 'city', db: Session = Depends(get_db)):
    from datetime import datetime
    from zoneinfo import ZoneInfo
    from app.services.region_heatmap import region_heatmap
    if days not in (7,14,30):
        raise HTTPException(422, '统计周期仅支持7、14或30天')
    today = datetime.now(ZoneInfo('Asia/Shanghai')).date()
    f = dict(dimension=dimension,timeRange='custom',startDate=(today-timedelta(days=days-1)).isoformat(),
             endDate=today.isoformat(),minHeat=0,maxHeat=1e12,region='',category='',
             _destination_ids=sorted(ready_destination_ids(db)))
    return {'code':200,'data':cached(db,None,f,'public-region-heat',lambda:region_heatmap(db,None,f))}


def admin(user=Depends(require('stats.read'))):
    if not ({'super_admin', 'tourism_admin'} & set(user.role_codes)):
        raise HTTPException(403, '仅管理员可访问旅游热度大屏')
    return user


def filters(dimension: Literal['city', 'province', 'scenic', 'grid'] = 'scenic',
            timeRange: Literal['7d', '14d', '30d', '90d', 'custom'] = '14d',
            category: str = Query('', max_length=50), region: str = Query('', max_length=100),
            minHeat: float = Query(0, ge=0, le=1e12), maxHeat: float = Query(1e12, ge=0, le=1e12),
            zoom: float = Query(12, ge=2, le=20), startDate: date | None = None, endDate: date | None = None):
    if minHeat > maxHeat:
        raise HTTPException(422, '最低热度不能超过最高热度')
    if timeRange == 'custom' and (not startDate or not endDate or startDate > endDate or endDate-startDate > timedelta(days=365)):
        raise HTTPException(422, '请选择不超过366天的有效起止日期')
    return dict(dimension=dimension, timeRange=timeRange, category=category, region=region,
                minHeat=minHeat, maxHeat=maxHeat, zoom=round(zoom, 1),
                startDate=startDate.isoformat() if startDate else None, endDate=endDate.isoformat() if endDate else None)


def scope_for(db, user, selected):
    if 'scope.all' in permissions(user):
        return None
    scope = region_for(db, user)
    if not scope:
        raise HTTPException(403, '请先分配管理城市')
    # Province filters are allowed only when the scoped city belongs to it; SQL
    # always retains the city predicate, so a filter can never expand access.
    from app.services.regions import normalize_province, province_aliases
    from app.models.region import CityRegion
    from sqlalchemy import or_
    aliases = province_aliases(normalize_province(selected)) if selected else []
    if selected and selected != scope and not db.scalar(select(Destination.id).where(Destination.city == scope,
        or_(Destination.province.in_(aliases),Destination.city.in_(select(CityRegion.city).where(CityRegion.province.in_(aliases)))))):
        raise HTTPException(403, '所选地区超出授权城市')
    return scope


@router.get('/api/admin/heatmap/regions')
def admin_region_heatmap(f=Depends(filters),user=Depends(admin),db: Session = Depends(get_db)):
    from app.services.region_heatmap import region_heatmap
    from app.services.regions import normalize_province, PROVINCES
    from app.models.region import CityRegion
    # Map aggregates are shared within a province. Keep scope_for and every
    # detail/overview endpoint city-scoped; this does not grant resource access.
    scope = scope_for(db,user,f['region'])
    province = None
    if scope is not None:
        aliases = list({scope, scope.removesuffix('市'), scope.removesuffix('市')+'市'})
        province = db.scalar(select(CityRegion.province).where(CityRegion.city.in_(aliases)))
        if not province:
            provinces = {normalize_province(p) for p in db.scalars(
                select(Destination.province).where(Destination.city.in_(aliases)))} & set(PROVINCES)
            if len(provinces) == 1:
                province = provinces.pop()
        province = normalize_province(province)
        if province not in PROVINCES:
            raise HTTPException(403, '管理城市的所属省份尚未配置，请联系系统管理员完善地区资料')
        # A local city filter must not erase neighboring cities on this shared
        # map. The other charts continue to honor the requested local filters.
        f = {**f, 'region': province}
    if f['dimension'] in ('scenic','grid'):
        f = {**f,'dimension':'city'}
    # Same province + filters => same cache entry, regardless of administrator.
    cache_scope = 'province:'+province if province else None
    result = cached(db,cache_scope,f,'province-region-heat',lambda:region_heatmap(db,None,f))
    return {'code':200,'data':{**result,'scope':province,'detailScope':scope}}


@router.get('/api/admin/heatmap/region-details')
def region_details(f=Depends(filters),user=Depends(admin),db: Session = Depends(get_db)):
    from app.services.heatmap_service import per_spot
    from datetime import UTC, datetime
    if not f['region']:
        raise HTTPException(422,'请选择省份或城市')
    s = per_spot(db,scope_for(db,user,f['region']),f,datetime.now(UTC))
    total = db.scalar(select(func.count()).select_from(s))
    q = select(s).order_by(s.c.score.desc(),s.c.id).limit(100)
    return dict(code=200,data=dict(items=[dict(r) for r in db.execute(q).mappings()],total=total))


@router.get('/api/admin/heatmap')
def get_heatmap(f=Depends(filters), user=Depends(admin), db: Session = Depends(get_db)):
    scope = scope_for(db, user, f['region'])
    return {'code': 200, 'data': cached(db, scope, f, 'heat', lambda: heatmap(db, scope, f))}


@router.get('/api/admin/heatmap/overview')
def get_overview(f=Depends(filters), user=Depends(admin), db: Session = Depends(get_db)):
    scope = scope_for(db, user, f['region'])
    return {'code': 200, 'data': cached(db, scope, f, 'overview', lambda: overview(db, scope, f))}


@router.get('/api/admin/heatmap/details')
def details(lng: float = Query(ge=73, le=136), lat: float = Query(ge=3, le=54),
            radius: float = Query(.05, ge=.001, le=180),
            aggregate: bool = False, west: float | None = None, south: float | None = None,
            east: float | None = None, north: float | None = None,
            f=Depends(filters), user=Depends(admin), db: Session = Depends(get_db)):
    from app.services.heatmap_service import per_spot
    from datetime import UTC, datetime
    values = [west,south,east,north]
    import math
    boxed = any(v is not None for v in values)
    if boxed and (any(v is None or not math.isfinite(v) for v in values) or not -180<=west<east<=180 or not -90<=south<north<=90):
        raise HTTPException(422, '网格范围无效')
    bounds = (west,south,east,north) if boxed else (lng-radius,lat-radius,lng+radius,lat+radius)
    s = per_spot(db, scope_for(db, user, f['region']), f, datetime.now(UTC),bounds=bounds)
    q = select(s).where(s.c.coordinate_system == 'GCJ02',s.c.lng.between(73,136),s.c.lat.between(3,54)).order_by(s.c.score.desc(), s.c.id)
    # A group's heat filter applies to its sum; do not wrongly reapply that
    # threshold to each individual attraction when opening grouped details.
    if not aggregate:
        q = q.where(s.c.score >= f['minHeat'], s.c.score <= f['maxHeat'])
    if boxed:
        q = q.where(s.c.lng < east, s.c.lat < north)
    total = db.scalar(select(func.count()).select_from(q.subquery()))
    return dict(code=200, data=dict(items=[dict(r) for r in db.execute(q.limit(100)).mappings()], total=total))


@router.get('/api/admin/heatmap/activity-stream')
async def stream(request: Request, f=Depends(filters), user=Depends(admin), db: Session = Depends(get_db)):
    scope = scope_for(db, user, f['region'])
    bind = db.get_bind()
    # Release the initial request transaction instead of occupying a pool slot
    # for the whole SSE connection. Each tick uses a short independent session.
    credentials = request.headers.get('Authorization', '').partition(' ')[2]
    db.close()
    # Fetch-based SSE carries the normal Bearer header; no token is put in a URL.
    async def messages():
        last = None
        for _ in range(120):  # bounded 10-minute connection; client reconnects
            if await request.is_disconnected():
                break
            def read():
                with Session(bind) as session:
                    # Refresh authorization throughout the stream (role/scope revocation).
                    from app.rbac import current_user
                    from fastapi.security import HTTPAuthorizationCredentials
                    current = admin(current_user(HTTPAuthorizationCredentials(scheme='Bearer', credentials=credentials), session))
                    if scope_for(session, current, f['region']) != scope:
                        return None
                    from app.services.heatmap_service import time_window
                    from datetime import UTC, datetime
                    start, end = time_window(f, datetime.now(UTC))
                    query = select(TourismBehavior.id, TourismBehavior.action_type, TourismBehavior.created_at, Attraction.name).join(Attraction, TourismBehavior.spot_id == Attraction.id).join(Destination).where(*spot_conditions(scope, f), TourismBehavior.created_at >= start, TourismBehavior.created_at < end)
                    if last is not None:
                        query = query.where(TourismBehavior.id > last)
                    return [dict(id=r.id, name=r.name, action=r.action_type, time=as_utc(r.created_at).isoformat()) for r in session.execute(query.order_by(TourismBehavior.id.desc()).limit(20))]
            try:
                rows = await asyncio.to_thread(read)
            except HTTPException:
                yield 'event: revoked\ndata: {}\n\n'
                return
            if rows is None:
                yield 'event: revoked\ndata: {}\n\n'
                return
            if rows:
                last = max(r['id'] for r in rows)
                yield 'data: ' + json.dumps(rows, ensure_ascii=False) + '\n\n'
            else:
                yield ': heartbeat\n\n'
            await asyncio.sleep(5)
    return StreamingResponse(messages(), media_type='text/event-stream', headers={'Cache-Control': 'no-cache', 'X-Accel-Buffering': 'no'})


class Observation(BaseModel):
    spot_id: int = Field(gt=0)
    action: Literal['view', 'navigate']


@router.post('/api/tourism/observations', status_code=202)
def observation(data: Observation, request: Request, user=Depends(optional_user), db: Session = Depends(get_db)):
    spot = db.get(Attraction, data.spot_id)
    if not spot or spot.managed_by_id is None or spot.destination_id not in ready_destination_ids(db):
        raise HTTPException(404, '景点尚未开放')
    if data.action == 'navigate' and not user:
        raise HTTPException(401, '请先登录后导航')
    raw = f'user:{user.id}' if user else f'guest:{request.client.host if request.client else ""}:{request.headers.get("user-agent", "")[:300]}'
    visitor = hashlib.sha256(raw.encode()).hexdigest()
    record_behavior(db, spot.id, data.action, visitor, user=user)
    db.commit()
    return {'accepted': True}
