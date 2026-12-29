"""Province choropleth: aggregate by administrative identity, not POI coordinates."""
from datetime import UTC, datetime
from sqlalchemy import select, func, case, and_
from app.models.region import CityRegion
from app.rbac import as_utc
from app.services.regions import PROVINCES, normalize_province
from app.services.geography import city_reference
from app.services.heatmap_service import per_spot


def region_heatmap(db, scope, filters, now=None):
    now = as_utc(now or datetime.now(UTC))
    s = per_spot(db, scope, filters, now)
    positioned = and_(s.c.lng.between(73,136),s.c.lat.between(3,54),s.c.coordinate_system=='GCJ02')
    # Missing POI coordinates cannot erase a correctly assigned province/city.
    rows = db.execute(select(s.c.city,s.c.province,func.sum(s.c.score),func.count(),
        func.avg(case((positioned,s.c.lng))),func.avg(case((positioned,s.c.lat))))
        .group_by(s.c.city,s.c.province)).all()
    catalog = {r.city.removesuffix('市'):r.province for r in db.scalars(select(CityRegion))}
    regions = {name:dict(name=name,count=0.0,spotCount=0,cityCount=0,filteredOut=False) for name in PROVINCES}
    cities, unknown = {}, 0
    city_mode = filters['dimension']=='city'
    for city, province, score, count, lng, lat in rows:
        city = (city or '').strip()
        ref = city_reference(city)
        province = normalize_province(province or catalog.get(city.removesuffix('市')) or ref.get('province'))
        if province not in regions:
            unknown += count
            continue
        score = float(score)
        if city_mode and not filters['minHeat'] <= score <= filters['maxHeat']:
            continue
        key = (province,city)
        item = cities.setdefault(key,dict(name=city or '未填写城市',province=province,count=0.0,spotCount=0,
            lng=lng if lng is not None else ref.get('longitude'),lat=lat if lat is not None else ref.get('latitude')))
        item['count'] += score
        item['spotCount'] += count
        region = regions[province]
        region['count'] += score
        region['spotCount'] += count
    for region in regions.values():
        region['count'] = round(region['count'],3)
        if not city_mode and not filters['minHeat'] <= region['count'] <= filters['maxHeat']:
            region.update(count=0.0,spotCount=0,filteredOut=True)
    cities = [dict(row,count=round(row['count'],3)) for row in cities.values() if not regions[row['province']]['filteredOut']]
    for row in cities:
        regions[row['province']]['cityCount'] += 1
    cities.sort(key=lambda row:(-row['count'],row['name']))
    values = list(regions.values())
    return dict(regions=values,cities=cities,max=max((r['count'] for r in values),default=0),
                cityMax=max((r['count'] for r in cities),default=0),total=round(sum(r['count'] for r in values),3),
                totalSpots=sum(r['spotCount'] for r in values),activeRegions=sum(r['count']>0 for r in values),
                unassignedSpots=unknown,updateTime=now.isoformat(),dimension='city' if city_mode else 'province')
