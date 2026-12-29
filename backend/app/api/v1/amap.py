"""Application endpoints: never forward Web Service keys to the browser."""
import httpx
import math
from fastapi import APIRouter, Depends, HTTPException, Request, Query
from fastapi.responses import Response
from pydantic import Field, field_validator

from app.agents.state import Contract
from app.agents.tools.mcp_gateway import MCPGateway, readiness, secret
from app.core.config import settings
from app.rbac import require
from app.services.amap_service import AMapService
from app.services.geography import city_reference
from app.db.session import get_db
from sqlalchemy.orm import Session
from typing import Literal
from app.services.destination_catalog import require_ready_city, planning_attractions, match_attraction

router = APIRouter(tags=['AMap maps'])


class MapStop(Contract):
    id: str = Field(min_length=1, max_length=100)
    name: str = Field(min_length=1, max_length=100)
    address: str = Field(default='', max_length=200)
    attraction_id: int | str | None = None


class MapRequest(Contract):
    destination: str = Field(min_length=1, max_length=100)
    stops: list[MapStop] = Field(max_length=112)
    mode: Literal['公共交通', '步行'] = '公共交通'

    @field_validator('stops')
    @classmethod
    def unique_ids(cls, rows):
        if len({row.id for row in rows}) != len(rows):
            raise ValueError('地点 ID 不能重复')
        return rows


@router.get('/api/maps/amap/config')
def map_config(destination: str = Query(default='', max_length=100), db: Session = Depends(get_db)):
    enabled = bool(secret(settings.amap_js_api_key) and secret(settings.amap_js_security_code))
    static_enabled = bool(secret(settings.amap_maps_api_key) or secret(settings.amap_metro_mcp_api_key))
    status, notice = readiness(settings, 'amap_metro')
    city = city_reference(destination)
    from app.services.destination_catalog import ready_cities
    domestic = city['country'] == '中国' and city['name'] in ready_cities(db)
    base_map = dict(provider='amap', center=[city['longitude'], city['latitude']] if domestic else [104, 35], zoom=11 if domestic else 4)
    return dict(enabled=enabled, js_key=secret(settings.amap_js_api_key) if enabled else '',
                base_map=base_map, map_style=settings.amap_map_style,
                static_enabled=static_enabled, renderer='js_sdk' if enabled else 'static' if static_enabled else 'unconfigured',
                service_host='/_AMapService', mcp_status=status, mcp_notice=notice,
                notice='高德交互地图已配置' if enabled else '已启用真实高德底图' if static_enabled else '请配置高德 Web服务 Key 或 Web端(JS API) Key')


@router.get('/api/maps/amap/static')
async def static_map(request: Request, lng: float = Query(ge=-180, le=180), lat: float = Query(ge=-85, le=85),
                     zoom: int = Query(ge=3, le=17), width: int = Query(ge=100, le=1024), height: int = Query(ge=100, le=1024),
                     user=Depends(require('plan.generate'))):
    key = secret(settings.amap_maps_api_key) or secret(settings.amap_metro_mcp_api_key)
    if not key:
        raise HTTPException(503, '请配置高德 Web服务 Key')
    try:
        content, media_type = await request.app.state.amap_static.get(key, lng, lat, zoom, width, height)
        return Response(content, media_type=media_type, headers={'Cache-Control': 'private, max-age=300'})
    except (httpx.HTTPError, ValueError):
        pass
    raise HTTPException(502, '高德底图不可用，请检查 Web服务 Key 的权限、配额或网络')


@router.get('/api/maps/amap/tiles/{z}/{x}/{y}')
async def raster_tile(z:int, x:int, y:int, request:Request, user=Depends(require('plan.generate'))):
    # These are fixed 512px crops from the supported static-map API, not an
    # undocumented provider tile proxy. Its calibrated world size is 512 * 2**z.
    if not 3 <= z <= 17 or not 0 <= x < 2**z or not 0 <= y < 2**z:
        raise HTTPException(422, '地图瓦片坐标无效')
    key=secret(settings.amap_maps_api_key) or secret(settings.amap_metro_mcp_api_key)
    if not key:
        raise HTTPException(503, '请配置高德 Web服务 Key')
    n=2**z
    lng=(x+.5)/n*360-180
    lat=math.degrees(math.atan(math.sinh(math.pi*(1-2*(y+.5)/n))))
    try:
        content,media_type=await request.app.state.amap_static.get(key,lng,lat,z,512,512,cache_ttl=2592000,vertical_padding=64)
        # Authenticated responses stay private; no shared cache of user sessions.
        return Response(content,media_type=media_type,headers={'Cache-Control':'private, max-age=2592000'})
    except (httpx.HTTPError,ValueError):
        raise HTTPException(502, '高德底图暂时不可用，请稍后重试') from None


@router.post('/api/maps/amap/itinerary')
async def itinerary(data: MapRequest, user=Depends(require('plan.generate')), db: Session = Depends(get_db)):
    city = require_ready_city(db, data.destination)
    catalog = planning_attractions(db, city)
    stops = []
    for row in data.stops:
        if isinstance(row.attraction_id, str) and row.attraction_id.startswith('ext-'):
            from app.models.scenic_evidence import ToolScenicEvidence
            snapshot = db.get(ToolScenicEvidence, row.attraction_id)
            if not snapshot or snapshot.city != city or snapshot.facts.get('name') != row.name:
                raise HTTPException(422, '补充景点缺少本市已核验的位置来源')
            facts = snapshot.facts
            stops.append(dict(id=row.id, name=facts['name'], address=facts['address'],
                location=[facts['longitude'],facts['latitude']], poi_id=facts['poi_id'], _verified_city=city,
                location_source='amap_mcp'))
            continue
        attraction = match_attraction(catalog, row.model_dump(exclude_none=True))
        stop = dict(id=row.id, name=attraction.name, address=attraction.address or '')
        if attraction.coordinate_system in ('GCJ02','GCJ-02') and attraction.longitude is not None and attraction.latitude is not None:
            stop.update(location=[attraction.longitude,attraction.latitude], _verified_city=city, location_source='database')
        stops.append(stop)
    data.destination = city
    db.rollback()
    result = await AMapService(MCPGateway(settings)).map_data(data.destination, stops, data.mode)
    from app.services.guide_maps import persist_map
    return persist_map(db,city,data.stops,data.mode,result)


# Official JS API security proxy: fixed upstreams, fixed paths, server-held jscode.
# Tile traffic is handled by the SDK itself; this is not a general-purpose proxy.
PROXY_HOSTS = {
    'v3/log/init': 'https://restapi.amap.com/',
    'v3/config/district': 'https://restapi.amap.com/',
    'v4/map/styles': 'https://webapi.amap.com/',
    'v3/vectormap': 'https://fmap01.amap.com/',
}


@router.get('/_AMapService/{path:path}')
async def security_proxy(path: str, request: Request):
    if path not in PROXY_HOSTS:
        raise HTTPException(404, '地图服务路径不存在')
    key, code = secret(settings.amap_js_api_key), secret(settings.amap_js_security_code)
    if not key or not code:
        raise HTTPException(503, '地图尚未配置')
    if request.query_params.get('key') != key or len(request.url.query) > 8192:
        raise HTTPException(400, '地图请求参数无效')
    params = [(k, v) for k, v in request.query_params.multi_items() if k not in ('jscode', 'key')]
    params.extend([('key', key), ('jscode', code)])
    host = PROXY_HOSTS[path]
    try:
        async with httpx.AsyncClient(timeout=15, follow_redirects=False) as client:
            response = await client.get(host+path, params=params)
        # Provider errors occasionally echo input parameters; do not disclose jscode.
        content = response.content.replace(code.encode(), b'[redacted]')
        return Response(content, status_code=response.status_code,
                        media_type=response.headers.get('content-type', 'application/json').split(';')[0],
                        headers={'Cache-Control': 'no-store'})
    except httpx.HTTPError:
        raise HTTPException(502, '高德地图服务暂时不可用') from None
