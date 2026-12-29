"""SQL aggregation at the attraction grain; coordinates are never guessed.

Redis keys include the database, authorization scope and *every* filter. Cache
failure falls back to SQL; no per-worker cache can leak scoped data.
"""
import hashlib
import json
import math
import logging
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo
from sqlalchemy import select, func, case, and_, or_, Integer
from app.core.config import settings
from app.models.attraction import Attraction as Spot
from app.models.destination import Destination
from app.models.tourism_behavior import TourismBehavior as Event
from app.rbac import as_utc
from app.services.tourism_events import WEIGHTS

log = logging.getLogger(__name__)
_redis = None
_retry_after = 0.0


def redis_client():
    global _redis, _retry_after
    import time
    if time.monotonic() < _retry_after:
        return None
    try:
        if _redis is None:
            from redis import Redis
            from redis.retry import Retry
            from redis.backoff import NoBackoff
            _redis = Redis.from_url(settings.redis_url.get_secret_value(), protocol=2, socket_connect_timeout=.2,
                                    socket_timeout=.3, retry=Retry(NoBackoff(),0), decode_responses=True)
        return _redis
    except Exception:
        _retry_after = time.monotonic() + 30
        return None


def cached(db, scope, filters, kind, compute):
    # SQLite fixtures deliberately bypass the shared production Redis.
    if db.get_bind().dialect.name == 'sqlite':
        return compute()
    key = 'tourism:heat:v1:' + hashlib.sha256(json.dumps([
        str(db.get_bind().url), scope, filters, kind], sort_keys=True, default=str).encode()).hexdigest()
    client = redis_client()
    if client:
        try:
            raw = client.get(key)
            if raw:
                return json.loads(raw)
        except Exception:
            cache_failure()
            client = None
    value = compute()
    if client:
        try:
            client.setex(key, 300 if kind in ('heat', 'public-heat', 'region-heat', 'public-region-heat', 'province-region-heat') else 25, json.dumps(value, ensure_ascii=False))
        except Exception:
            cache_failure()
    return value


def cache_failure():
    global _retry_after
    import time
    _retry_after = time.monotonic() + 30
    log.warning('Tourism cache unavailable; serving SQL results for 30 seconds')


def time_window(filters, now):
    zone = ZoneInfo('Asia/Shanghai')
    end = now
    if filters['timeRange'] == 'custom':
        start = datetime.fromisoformat(filters['startDate']).replace(tzinfo=zone).astimezone(UTC)
        end = min(now, (datetime.fromisoformat(filters['endDate']) + timedelta(days=1)).replace(tzinfo=zone).astimezone(UTC))
    else:
        # Match the public map's Beijing calendar days, including today. Rolling
        # 24-hour windows made the same period disagree at the first day's edge.
        today = now.astimezone(zone).date()
        start = datetime.combine(today-timedelta(days=int(filters['timeRange'][:-1])-1),
                                 datetime.min.time(), tzinfo=zone).astimezone(UTC)
    return start, end


def spot_conditions(scope, filters):
    conditions = [Destination.country == '中国', Spot.managed_by_id.is_not(None)]
    # Internal-only catalog boundary supplied by the public controller. The
    # public endpoint never accepts IDs/scope from query parameters.
    if '_destination_ids' in filters:
        conditions.append(Destination.id.in_(filters['_destination_ids']))
    if scope is not None:
        conditions.append(Destination.city == scope)
    if filters.get('region'):
        from app.services.regions import normalize_province, province_aliases, PROVINCES
        from app.models.region import CityRegion
        region = filters['region']
        province = normalize_province(region)
        if province in PROVINCES:
            aliases = province_aliases(province)
            conditions.append(or_(Destination.city==region,Destination.province.in_(aliases),
                Destination.city.in_(select(CityRegion.city).where(CityRegion.province.in_(aliases)))))
        else:
            conditions.append(or_(Destination.city==region,Destination.province==region))
    if filters.get('category'):
        conditions.append(Spot.category == filters['category'])
    return conditions


def per_spot(db, scope, filters, now, bounds=None):
    start, end = time_window(filters, now)
    weight = case(WEIGHTS, value=Event.action_type, else_=0)
    decay = case((Event.created_at >= now-timedelta(days=7), 1.0),
                 (Event.created_at >= now-timedelta(days=30), .5), else_=.2)
    # Crucial: group by spot_id BEFORE the left join; the old screen only counted cities.
    conditions = spot_conditions(scope, filters)
    if bounds:
        west,south,east,north = bounds
        conditions += [Spot.longitude.between(west,east),Spot.latitude.between(south,north)]
        if db.get_bind().dialect.name == 'postgresql':
            conditions += [Spot.longitude.between(-180,180),Spot.latitude.between(-90,90),
                func.point(Spot.longitude,Spot.latitude).op('<@')(func.box(func.point(west,south),func.point(east,north)))]
    heat_query = select(Event.spot_id, func.sum(weight*decay).label('score')).where(
        Event.created_at >= start, Event.created_at < end)
    if scope is not None or filters.get('region') or filters.get('category') or bounds or '_destination_ids' in filters:
        # Local dashboards/details must not aggregate every other city's ledger.
        matching = select(Spot.id).join(Destination).where(*conditions)
        heat_query = heat_query.where(Event.spot_id.in_(matching))
    heat = heat_query.group_by(Event.spot_id).subquery()
    statement = select(Spot.id.label('id'), Spot.name, Spot.longitude.label('lng'), Spot.latitude.label('lat'),
        Spot.level, Spot.category, Spot.coordinate_system, Destination.city, Destination.province,
        func.coalesce(heat.c.score, 0.0).label('score')).join(Destination).outerjoin(
        heat, heat.c.spot_id == Spot.id).where(*conditions)
    # PostgreSQL prepared generic plans badly underestimate parameterized coordinate
    # ranges, and can turn this left join into O(spots * grouped-events). Materialize
    # the scored catalog before applying geographic aggregation/coordinate filters.
    return statement.cte('tourism_spot_heat').prefix_with('MATERIALIZED', dialect='postgresql')


def heatmap(db, scope, filters, now=None):
    now = as_utc(now or datetime.now(UTC))
    spots = per_spot(db, scope, filters, now)
    # Unknown, swapped, missing and (0,0) coordinates never fall back to a city center.
    valid = and_(spots.c.lng.between(73, 136), spots.c.lat.between(3, 54), spots.c.coordinate_system == 'GCJ02')
    catalog_valid = and_(Spot.longitude.between(73,136), Spot.latitude.between(3,54), Spot.coordinate_system == 'GCJ02')
    # Catalog diagnostics need no event join. One scan supplies counts and extent,
    # rather than materializing the full scored catalog three extra times.
    diagnostics = db.execute(select(func.count(),func.sum(case((func.coalesce(catalog_valid,False),0),else_=1)),
        func.min(case((catalog_valid,Spot.longitude))),func.max(case((catalog_valid,Spot.longitude))),
        func.min(case((catalog_valid,Spot.latitude))),func.max(case((catalog_valid,Spot.latitude))))
        .select_from(Spot).join(Destination).where(*spot_conditions(scope,filters))).one()
    total_spots, missing = diagnostics[0], diagnostics[1] or 0
    dimension = filters['dimension']
    if dimension == 'scenic' and total_spots > 50000:
        dimension = 'grid'
    step = max(.002, 360 / 2**filters['zoom'] * 48 / 256)
    if total_spots > 5000 and dimension in ('scenic', 'grid'):
        bounds = diagnostics[2:]
        if bounds[0] is not None:
            # Start near the payload budget instead of repeating a 50k-group
            # aggregation at many successively coarser resolutions.
            width, height = max(bounds[1]-bounds[0], .002), max(bounds[3]-bounds[2], .002)
            step = max(step, math.sqrt(width*height/4000))

    def query(mode, grid_step):
        if mode == 'scenic':
            q = select(spots.c.id, spots.c.name, spots.c.lng, spots.c.lat, spots.c.score.label('count'),
                       spots.c.level, spots.c.city, spots.c.province, spots.c.category,
                       func.cast(1, Integer).label('spotCount')).where(valid)
            return q.where(spots.c.score >= filters['minHeat'], spots.c.score <= filters['maxHeat'])
        keys = [spots.c.city] if mode == 'city' else [spots.c.province] if mode == 'province' else [
            func.floor(spots.c.lng/grid_step), func.floor(spots.c.lat/grid_step)]
        score = func.sum(spots.c.score)
        # Centroid of actual valid attractions in this group, not a hard-coded reference.
        columns = [func.min(spots.c.id).label('id'),
            (keys[0] if mode != 'grid' else func.min(spots.c.city)).label('name'),
            func.avg(spots.c.lng).label('lng'), func.avg(spots.c.lat).label('lat'), score.label('count'),
            func.count().label('spotCount')]
        if mode == 'grid':
            columns += [(keys[0]*grid_step).label('west'),(keys[1]*grid_step).label('south'),
                        ((keys[0]+1)*grid_step).label('east'),((keys[1]+1)*grid_step).label('north')]
        return select(*columns).where(valid).group_by(*keys).having(
                score >= filters['minHeat'], score <= filters['maxHeat'])

    # Bounded payload without silently discarding points. Increase grid size if needed.
    rows = list(db.execute(query(dimension, step).limit(5001)).mappings())
    while len(rows) > 5000:
        dimension = 'grid'
        step *= 2
        rows = list(db.execute(query(dimension, step).limit(5001)).mappings())
    points = [{**dict(row), 'count': round(float(row['count']), 3)} for row in rows]
    points.sort(key=lambda p: (-p['count'], p['id']))
    return dict(points=points, max=max((p['count'] for p in points), default=0),
                total=round(sum(p['count'] for p in points), 3), updateTime=now.isoformat(),
                dimension=dimension, requestedDimension=filters['dimension'],
                totalSpots=total_spots, unmappedSpots=missing, gridSize=step if dimension == 'grid' else None,
                coordinateSystem='GCJ02')


def overview(db, scope, filters, now=None):
    now = as_utc(now or datetime.now(UTC))
    start, end = time_window(filters, now)
    conditions = spot_conditions(scope, filters)
    events = select(Event.id, Event.spot_id, Event.user_id, Event.visitor, Event.action_type,
        Event.created_at, Event.source_id, Event.origin_province, Spot.name, Spot.longitude.label('lng'), Spot.latitude.label('lat'))
    events = events.join(Spot, Event.spot_id == Spot.id).join(Destination).where(*conditions)
    zone = ZoneInfo('Asia/Shanghai')
    today = now.astimezone(zone).replace(hour=0, minute=0, second=0, microsecond=0).astimezone(UTC)
    # Counts and trends execute in SQL; Python receives only daily buckets, not the event ledger.
    def counts(a, b):
        e = events.where(Event.created_at >= a, Event.created_at < b).subquery()
        row = db.execute(select(
            func.sum(case((e.c.action_type == 'view', 1), else_=0)),
            func.count(func.distinct(e.c.source_id)),
            func.count(func.distinct(e.c.user_id)))).one()
        return [int(v or 0) for v in row]
    current, previous = counts(today, now), counts(today-timedelta(days=1), now-timedelta(days=1))
    covered = db.scalar(select(func.count()).select_from(Spot).join(Destination).where(*conditions)) or 0
    stats = []
    for i, (key, label) in enumerate([('views', '今日浏览'), ('generations', '今日生成攻略'), ('active', '今日活跃用户')]):
        base = previous[i]
        stats.append(dict(key=key, label=label, value=current[i], change=round((current[i]-base)/base*100, 1) if base else None))
    stats.append(dict(key='spots', label='覆盖景点', value=covered, change=None))
    s = per_spot(db, scope, filters, now)
    ranks = [dict(r) for r in db.execute(select(s).where(s.c.score > 0).order_by(s.c.score.desc(), s.c.id).limit(10)).mappings()]
    period = events.where(Event.created_at >= start, Event.created_at < end).subquery()
    categories = [dict(name=name, value=count) for name, count in db.execute(select(Spot.category, func.count()).join(Destination).where(*conditions).group_by(Spot.category))]
    origins = [dict(name=name or '未提供', value=count) for name, count in db.execute(select(
        period.c.origin_province, func.count(func.distinct(period.c.visitor))).group_by(period.c.origin_province))]
    # SQL timezone normalization for PostgreSQL; SQLite fixtures store UTC timestamps.
    stamp = Event.created_at.op('AT TIME ZONE')('Asia/Shanghai') if db.get_bind().dialect.name == 'postgresql' else func.datetime(Event.created_at, '+8 hours')
    day = func.date(stamp)
    trend_start = max(start, today-timedelta(days=89))
    q = select(day, func.count(), func.sum(case(WEIGHTS, value=Event.action_type, else_=0))).select_from(Event).join(Spot).join(Destination).where(
        *conditions, Event.created_at >= trend_start, Event.created_at < end).group_by(day).order_by(day)
    trend_rows = {str(d): dict(date=str(d), events=int(n), score=float(score)) for d, n, score in db.execute(q)}
    trends = []
    cursor = trend_start.astimezone(zone).date()
    while cursor <= end.astimezone(zone).date():
        label = cursor.isoformat()
        trends.append(trend_rows.get(label, dict(date=label, events=0, score=0)))
        cursor += timedelta(days=1)
    activity = [dict(id=r.id, name=r.name, action=r.action_type, time=as_utc(r.created_at).isoformat()) for r in db.execute(
        events.where(Event.created_at >= start, Event.created_at < end).order_by(Event.id.desc()).limit(20))]
    choices = select(Destination.city, Destination.province).join(Spot).where(*spot_conditions(scope, {})).distinct().order_by(Destination.province, Destination.city)
    regions = [dict(city=c, province=p or '') for c, p in db.execute(choices)]
    return dict(stats=stats, ranks=ranks, categories=categories, origins=origins, trends=trends,
                activity=activity, regions=regions, updateTime=now.isoformat(), scope=scope,
                definitions=dict(change='较昨日同期自然日，昨日为零时不计算百分比', heat='浏览×1 + 收藏×3 + 生成×5 + 导航×8；7天内×1，30天内×0.5，更早×0.2'))
