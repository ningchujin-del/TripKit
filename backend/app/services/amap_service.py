"""Real AMap MCP POIs and routes, independent of model tool selection."""
import asyncio
import json
import math
import re
import httpx
from collections import OrderedDict
from datetime import UTC, datetime
from time import monotonic, perf_counter
from urllib.parse import urlsplit

from jsonschema import Draft202012Validator

from app.agents.tools.mcp_gateway import MCPGateway, readiness, service_config, secret
from app.agents.services.model_adapter import ensure_external_budget, record_elapsed


AMAP_POI_QUOTA_CODE = '10044'
AMAP_POI_QUOTA_NOTICE = '高德地点搜索已达到账号日调用上限（10044），请在高德开放平台检查配额，恢复后重试'


def coordinate(value):
    try:
        parts = value.split(',') if isinstance(value, str) else value
        lng, lat = map(float, parts)
        if math.isfinite(lng) and math.isfinite(lat) and -180 <= lng <= 180 and -90 <= lat <= 90:
            return [lng, lat]
    except (TypeError, ValueError):
        pass
    return None


def amap_city_matches(row, city):
    def normalize(value):
        return re.sub(r'\s', '', value if isinstance(value, str) else '').removesuffix('市')

    expected = normalize(city)
    actual = normalize(row.get('cityname')) or normalize(row.get('city'))
    if not actual and expected in {'北京', '上海', '天津', '重庆'}:
        actual = normalize(row.get('pname')) or normalize(row.get('province'))
    return bool(expected and actual == expected)


def decode_result(response):
    if response.isError:
        raise ValueError('高德工具未成功返回数据')
    data = getattr(response, 'structuredContent', None)
    if data is None:
        for item in response.content:
            if getattr(item, 'type', '') == 'text':
                try:
                    data = json.loads(item.text)
                    break
                except (ValueError, TypeError):
                    continue
    if not isinstance(data, dict):
        raise ValueError('高德返回结果无法解析')
    if str(data.get('status', '1')) == '0' or data.get('success') is False:
        raise ValueError('高德拒绝查询，请检查 Key 类型、权限或配额')
    if isinstance(data.get('data'), dict):
        return data['data']
    return data


def route_details(data):
    route = data.get('route', data)
    alternatives = [row for row in (route.get('paths') or route.get('transits') or []) if isinstance(row, dict)]
    if not alternatives:
        return None
    def number(value):
        try:
            result = float(value)
            return result if math.isfinite(result) and result >= 0 else None
        except (TypeError, ValueError):
            return None

    def duration(option):
        cost = option.get('cost') if isinstance(option.get('cost'), dict) else {}
        return number(option.get('duration', cost.get('duration')))

    if route.get('transits'):
        first = min(alternatives, key=lambda row: duration(row) if duration(row) is not None else math.inf)
    else:
        first = alternatives[0]
    lines = []

    def walk(value):
        if isinstance(value, dict):
            polyline = value.get('polyline')
            if isinstance(polyline, str):
                path = [point for part in polyline.split(';') if (point := coordinate(part))]
                if len(path) > 1:
                    lines.append(path)
            for key, child in value.items():
                if key != 'polyline':
                    walk(child)
        elif isinstance(value, list):
            for child in value:
                walk(child)

    walk(first)
    seconds = duration(first)
    names = []
    for segment in first.get('segments', []):
        for line in segment.get('bus', {}).get('buslines', []):
            if isinstance(line.get('name'), str):
                names.append(line['name'])
    return dict(paths=lines, distance_m=number(first.get('distance')),
                minutes=math.ceil(seconds/60) if seconds is not None else None,
                summary=' → '.join(dict.fromkeys(names))[:500], source='amap_mcp')


class AMapService:
    def __init__(self, gateway: MCPGateway, *, prefer_web=False):
        self.gateway = gateway
        self.config = gateway.config
        self.prefer_web = prefer_web
        self._area_cache = OrderedDict()
        self._poi_quota_exhausted = False

    async def _web_lookup(self, path, **params):
        key = secret(self.config.amap_maps_api_key) or secret(self.config.amap_metro_mcp_api_key)
        if not key:
            return {}
        try:
            async with asyncio.timeout(8), httpx.AsyncClient(follow_redirects=False) as client:
                response = await client.get('https://restapi.amap.com/'+path, params={'key': key, **params})
                response.raise_for_status()
                data = response.json()
            if isinstance(data, dict):
                if str(data.get('status')) == '1':
                    return data
                if path.endswith('/place/text') and str(data.get('infocode')) == AMAP_POI_QUOTA_CODE:
                    self._poi_quota_exhausted = True
        except (httpx.HTTPError, TimeoutError, ValueError):
            pass
        return {}

    async def geocode_attraction(self, city, name, address):
        def normalized(value):
            return re.sub(r'[\s，,、]', '', value)

        def candidates(data):
            found = {}
            for row in (data.get('geocodes') or data.get('results') or []):
                if not isinstance(row, dict) or not amap_city_matches(row, city):
                    continue
                # A street, district or city centroid cannot locate a specific attraction.
                if row.get('level') not in ('兴趣点', '门址', '门牌号', '单元号', '楼层', '房间号'):
                    continue
                if not (point := coordinate(row.get('location'))):
                    continue
                district = row.get('district')
                formatted = row.get('formatted_address')
                district = district if isinstance(district, str) else ''
                street, number = row.get('street'), row.get('number')
                if not isinstance(formatted, str) and isinstance(street, str) and isinstance(number, str):
                    formatted = district + street + number
                found[tuple(point)] = dict(poi_id=None, name=name or address, city=city,
                    address=formatted if isinstance(formatted, str) and formatted else '',
                    district=district,
                    longitude=point[0], latitude=point[1])
            rows = list(found.values())
            entered = normalized(address)
            exact = [row for row in rows if (value := normalized(row['address']))
                     and (value.endswith(entered) or entered.endswith(value))]
            return [{**row, 'address': row['address'] or address} for row in (exact or rows)[:3]]

        result = candidates(await self._web_lookup('v3/geocode/geo', address=address, city=city)) if self.prefer_web else []
        if result or readiness(self.config, 'amap_metro')[0] != 'configured':
            return result
        cfg = service_config(self.config, 'amap_metro')
        try:
            async with asyncio.timeout(self.config.mcp_total_timeout_seconds), self.gateway.connector(cfg) as session:
                tools = await self.gateway._tools(session, cfg)
                data = await self._call(session, cfg, tools, 'maps_geo', dict(city=city, address=address))
            return candidates(data)
        except Exception:
            return []

    async def discover_attractions(self, city, keywords='旅游景点', limit=10):
        """Search real tourism POIs when the local city catalogue is empty."""
        status, notice = readiness(self.config, 'amap_metro')
        result = dict(status=status, notice=notice, source='amap_mcp', candidates=[],
                      fetched_at=datetime.now(UTC).isoformat())
        limit = min(15, max(1, limit))
        cfg = service_config(self.config, 'amap_metro') if status == 'configured' else None
        quota_result = {**result, 'status': 'quota_exhausted', 'source': 'amap_web',
                        'error_code': AMAP_POI_QUOTA_CODE, 'notice': AMAP_POI_QUOTA_NOTICE}

        def candidate(row):
            point = coordinate(row.get('location'))
            name = row.get('name')
            if (not row.get('id') or not amap_city_matches(row, city) or not point or not isinstance(name, str)
                    or not name or re.search(r'公交站|地铁站|停车场|售票处|游客中心', name)):
                return None
            category = str(row.get('type') or '')
            desired = re.search(
                r'风景|景点|公园|博物|纪念|古城|古镇|景区|寺|庙|文化|故居|遗址|园林|展览|美术|'
                r'街区|市集|艺术|展馆|剧场|剧院|书店|文创|乐园|体验|观景|平台|夜市|码头|游船|写真|摄影|livehouse',
                name+' '+category, re.I)
            if not str(row.get('typecode') or '').startswith(('11', '1401', '1402')) and not desired:
                return None
            value = dict(poi_id=str(row['id']), name=name[:100], city=city,
                         address=row.get('address') if isinstance(row.get('address'), str) else '',
                         longitude=point[0], latitude=point[1], category=category[:200])
            if self.prefer_web:
                from app.agents.tools.scenic_photos import poi_image_url
                photos = row.get('photos')
                value['image_url'] = poi_image_url(row.get('photo')) or next((
                    url for photo in (photos if isinstance(photos, list) else []) if isinstance(photo, dict)
                    and (url := poi_image_url(photo.get('url')))
                ), '')
            return value

        # The Web Service search returns full POIs in one response, including photos.
        if self.prefer_web and not self._poi_quota_exhausted:
            data = await self._web_lookup('v5/place/text', keywords=keywords, region=city,
                                          city_limit='true', show_fields='photos', page_size=limit)
            if not data and not self._poi_quota_exhausted:
                data = await self._web_lookup('v3/place/text', keywords=keywords, city=city,
                                              citylimit='true', extensions='all', offset=limit, page=1)
            rows = list({point['poi_id']: point for row in (data.get('pois') or []) if isinstance(row, dict)
                         and (point := candidate(row))}.values())[:limit]
            if rows:
                return {**result, 'status': 'available', 'source': 'amap_web', 'candidates': rows,
                        'notice': f'已取得{len(rows)}个同城景点地点资料；票价与开放时间未知'}
        if self._poi_quota_exhausted and (not cfg or urlsplit(cfg['url']).hostname == 'mcp.amap.com'):
            return quota_result
        if not cfg:
            return result
        try:
            async with asyncio.timeout(min(30, self.config.mcp_total_timeout_seconds)):
                async with self.gateway.connector(cfg) as session:
                    tools = await self.gateway._tools(session, cfg)
                    search_tool = tools.get('maps_text_search')
                    schema = search_tool.inputSchema if search_tool else {}
                    required = schema.get('required', []) if isinstance(schema, dict) else []
                    args = dict(keywords=keywords, city=city, citylimit=True,
                                offset=limit, page=1)
                    if 'types' in required:
                        args['types'] = '110000'
                    data = await self._call(session, cfg, tools, 'maps_text_search', args)
                    rows = [row for row in data.get('pois', []) if isinstance(row, dict) and row.get('id')]
                    semaphore = asyncio.Semaphore(3)
                    async def detail(search_row):
                        row = dict(search_row)
                        try:
                            if not coordinate(row.get('location')) or not amap_city_matches(row, city):
                                async with semaphore, asyncio.timeout(8):
                                    extra = await self._call(session, cfg, tools, 'maps_search_detail', {'id': row['id']})
                                if isinstance(extra.get('pois'), list):
                                    extra = next((p for p in extra['pois'] if isinstance(p, dict) and p.get('id') == row['id']), {})
                                row.update(extra)
                            return candidate(row)
                        except (TimeoutError, ValueError, TypeError, KeyError):
                            return None
                    found = await asyncio.gather(*(detail(row) for row in rows[:limit]))
                    result['candidates'] = list({row['poi_id']: row for row in found if row}.values())
            result.update(status='available' if result['candidates'] else 'no_result',
                          notice=f'已取得{len(result["candidates"])}个同城景点地点资料；票价与开放时间未知')
        except Exception:
            result.update(status='unavailable', notice='景点地图检索暂时不可用，未生成地点数据')
        if self._poi_quota_exhausted and not result['candidates']:
            return quota_result
        return result

    async def _route_geometry(self, origin, destination, city, mode):
        route = await self._direct_route(origin, destination, city, mode)
        return route['paths'] if route else []

    async def _direct_route(self, origin, destination, city, mode, travel_date=None):
        from app.agents.tools.tool_registry import scoped_travel_tool
        if not scoped_travel_tool('amap_metro', {'city': city, **({'date': travel_date} if travel_date else {})}):
            return None
        key = secret(self.config.amap_maps_api_key) or secret(self.config.amap_metro_mcp_api_key)
        if not key:
            return None
        path = ('walking' if mode == '步行' else 'driving' if mode in ('驾车', '自驾', '打车')
                else 'transit/integrated')
        cache_key = ('amap_web_route', origin, destination, city, path, travel_date)
        started = perf_counter()
        try:
            budget = ensure_external_budget()
            limit = self.config.mcp_timeout_seconds
            async with asyncio.timeout(limit if budget is None else min(limit, budget)):
                return await self.gateway.cached_read(cache_key, lambda: self._fetch_direct_route(
                    key, origin, destination, city, path, travel_date), ttl=120)
        except TimeoutError:
            return None
        finally:
            record_elapsed('tool_ms', started)

    async def _fetch_direct_route(self, key, origin, destination, city, path, travel_date=None):
        params = dict(key=key, origin=origin, destination=destination, city=city, cityd=city)
        if travel_date and path == 'transit/integrated':
            params['date'] = travel_date
        try:
            async with httpx.AsyncClient(timeout=self.config.mcp_timeout_seconds, follow_redirects=False) as client:
                response = await client.get('https://restapi.amap.com/v3/direction/'+path, params=params)
                response.raise_for_status()
                data = response.json()
            if str(data.get('status')) != '1':
                return None
            return route_details(data)
        except Exception:
            return None

    async def _complete_areas(self, city, points):
        key = secret(self.config.amap_maps_api_key) or secret(self.config.amap_metro_mcp_api_key)
        if not key:
            return
        city_key = city.removesuffix('市')
        semaphore = asyncio.Semaphore(4)
        pending = []
        for point in points:
            if point.get('district') or point.get('adcode'):
                continue
            coords = ','.join(map(str, point['location']))
            cached = self._area_cache.get((city, coords))
            if cached and monotonic() - cached[0] < 600:
                point.update(cached[1])
            else:
                pending.append((point, coords))
        if not pending:
            return

        def record(point, coords, geocode):
            if not isinstance(geocode, dict):
                return
            address = geocode.get('addressComponent')
            if not isinstance(address, dict):
                return
            located = address.get('city') or address.get('province')
            if not isinstance(located, str) or located.removesuffix('市') != city_key:
                return
            values = {field: address[field] for field in ('district', 'adcode')
                      if isinstance(address.get(field), str) and address[field]}
            if values:
                values['area_source'] = 'amap_webservice'
                point.update(values)
                self._area_cache[(city, coords)] = monotonic(), values
                if len(self._area_cache) > 256:
                    self._area_cache.popitem(last=False)

        async with httpx.AsyncClient(timeout=self.config.mcp_timeout_seconds, follow_redirects=False) as client:
            async def query(location, batch=False):
                try:
                    async with semaphore:
                        response = await client.get('https://restapi.amap.com/v3/geocode/regeo',
                            params=dict(key=key, location=location, extensions='base', batch=str(batch).lower()))
                    response.raise_for_status()
                    data = response.json()
                    return data if isinstance(data, dict) and str(data.get('status')) == '1' else {}
                except (httpx.HTTPError, ValueError, TypeError):
                    return {}

            async def lookup(point, coords):
                data = await query(coords)
                record(point, coords, data.get('regeocode'))

            async def lookup_batch(batch):
                data = await query('|'.join(coords for _, coords in batch), batch=True)
                results = data.get('regeocodes')
                if isinstance(results, list) and len(results) == len(batch):
                    for (point, coords), geocode in zip(batch, results):
                        record(point, coords, geocode)

            try:
                async with asyncio.timeout(15):
                    if len(pending) > 1:
                        await asyncio.gather(*(lookup_batch(pending[start:start+20]) for start in range(0, len(pending), 20)))
                    await asyncio.gather(*(lookup(point, coords) for point, coords in pending if not point.get('area_source')))
            except TimeoutError:
                pass

    async def check_transit_pairs(self, city, pairs, travel_date=None):
        if not pairs or readiness(self.config, 'amap_metro')[0] != 'configured':
            return []
        cfg = service_config(self.config, 'amap_metro')
        verified = []
        semaphore = asyncio.Semaphore(4)
        try:
            async with asyncio.timeout(18), self.gateway.connector(cfg) as session:
                tools = await self.gateway._tools(session, cfg)

                async def check(left, right):
                    origin = ','.join(map(str, left['location']))
                    destination = ','.join(map(str, right['location']))
                    async with semaphore:
                        try:
                            data = await self._call(session, cfg, tools, 'maps_direction_transit_integrated',
                                dict(origin=origin, destination=destination, city=city, cityd=city,
                                     **({'date': travel_date} if travel_date else {})))
                            route = route_details(data)
                        except (ValueError, TimeoutError, TypeError, httpx.HTTPError):
                            route = None
                        if not route or route['minutes'] is None:
                            route = await self._direct_route(origin, destination, city, '公共交通', travel_date)
                    if route and route['minutes'] is not None:
                        verified.append(dict(origin=left['name'], destination=right['name'], minutes=route['minutes'],
                                             fetched_at=datetime.now(UTC).isoformat()))

                await asyncio.gather(*(check(left, right) for left, right in pairs))
        except Exception:
            pass
        return verified

    async def _complete_routes(self, result, stops, city, mode, travel_date=None):
        """Real Web Service geometry can supplement an unavailable MCP route."""
        if not (secret(self.config.amap_maps_api_key) or secret(self.config.amap_metro_mcp_api_key)):
            return
        points = {p['id']:p for p in result['points']}
        existing = {(r['from'],r['to']) for r in result['routes'] if r.get('paths')}
        semaphore=asyncio.Semaphore(3)
        async def leg(left,right):
            pair=(left['id'],right['id'])
            if pair in existing or pair[0] not in points or pair[1] not in points:
                return
            async with semaphore:
                a,b=points[pair[0]],points[pair[1]]
                route=await self._direct_route(','.join(map(str,a['location'])),','.join(map(str,b['location'])),city,mode,travel_date)
            if route and route['paths']:
                result['routes'][:]=[r for r in result['routes'] if (r['from'],r['to'])!=pair]
                result['routes'].append({**route,'from':pair[0],'to':pair[1],'mode':mode,'geometry_source':'amap_webservice'})
        try:
            async with asyncio.timeout(18):
                await asyncio.gather(*(leg(a,b) for a,b in zip(stops,stops[1:])))
        except TimeoutError:
            pass

    async def _call(self, session, cfg, tools, name, args):
        from app.agents.tools.tool_registry import scoped_travel_tool, travel_tool_scope
        if not scoped_travel_tool('amap_metro', args):
            raise ValueError('高德工具参数超出本次旅行任务范围')
        tool = tools.get(name)
        if tool is None:
            raise ValueError('高德服务未开放所需工具，请检查 MCP 工具白名单')
        if travel_tool_scope.get() is not None and not self.gateway.registry.register('amap_metro', [tool], cfg):
            raise ValueError('旅行地图工具未通过只读注册校验')
        # Only send parameters that this server actually advertises.
        properties = tool.inputSchema.get('properties', {})
        request_args = args
        args = {key: value for key, value in args.items() if key in properties}
        if list(Draft202012Validator(tool.inputSchema).iter_errors(args)):
            raise ValueError('高德工具参数定义不兼容')
        cache_key = ('amap_mcp', name, json.dumps(request_args, ensure_ascii=False, sort_keys=True))
        started = perf_counter()
        try:
            budget = ensure_external_budget()
            limit = self.config.mcp_timeout_seconds
            async with asyncio.timeout(limit if budget is None else min(limit, budget)):
                return await self.gateway.cached_read(cache_key,
                    lambda: self._call_amap_tool(session, name, args), ttl=120)
        finally:
            record_elapsed('tool_ms', started)

    async def _call_amap_tool(self, session, name, args):
        from app.agents.tools.tool_registry import travel_tool_scope
        if travel_tool_scope.get() is None:
            return decode_result(await session.call_tool(name, args))
        from app.agents.services.observations import record_tool
        response = await self.gateway._invoke_tool(session, 'amap_metro', name, args)
        result = decode_result(response)
        record_tool(name, 'available' if result else 'no_result', source='amap_metro',
                    fetched_at=datetime.now(UTC).isoformat())
        return result

    async def _locate(self, session, cfg, tools, destination, stop):
        name = stop['name'].strip()
        if not name or name.startswith('待选择'):
            return None
        data = await self._call(session, cfg, tools, 'maps_text_search',
                                dict(keywords=name, city=destination, citylimit=True))
        pois = data.get('pois', [])
        def normalize(value):
            value = re.sub(r'[\s·（）()\-]', '', value or '').lower()
            value = value.replace('旧居', '故居')
            value = value.replace('路步行街', '步行街')
            for prefix in (destination.rstrip('市'), '风景名胜区', '风景区'):
                if prefix:
                    value = value.replace(prefix, '')
            return value
        candidates = [row for row in pois if isinstance(row, dict) and isinstance(row.get('name'), str)]
        # An attraction and its nearby bus stop often share a name. Never snap
        # a visit to a station/parking lot unless the user actually requested one.
        if not re.search(r'地铁|公交|火车|高铁|车站|站点|码头|机场|停车', name):
            candidates = [row for row in candidates if not str(row.get('typecode', '')).startswith('15')
                          and not re.search(r'公交站|地铁站|停车场|售票处|游客中心', row['name'])]
        exact = [row for row in candidates if normalize(row.get('name')) == normalize(name)]
        matches = exact or [row for row in candidates if normalize(name) in normalize(row.get('name'))]
        if not matches:
            # Older documents may use a route title as a stop name. Resolve
            # only its explicitly named primary POI, displaying AMap's actual
            # matched name; never pretend a combined route is a single POI.
            primary = re.split(r'[（(、→—]|与', name, maxsplit=1)[0].strip().replace('路步行街', '步行街')
            if primary and primary != name:
                resolved = await self._locate(session, cfg, tools, destination, {**stop, 'name': primary})
                if resolved:
                    resolved['requested_name'] = name
                    resolved['matched_primary'] = True
                return resolved
            return None
        city_key = lambda value: re.sub(r'\s', '', value if isinstance(value, str) else '').removesuffix('市')
        for candidate in matches:
            row = dict(candidate)
            # Verify the returned administrative city rather than accepting a
            # nearby out-of-city namesake or assigning the requested city to it.
            if row.get('id') and (not coordinate(row.get('location')) or not (row.get('cityname') or row.get('city'))
                                  or not (row.get('adname') or row.get('adcode'))):
                detail = await self._call(session, cfg, tools, 'maps_search_detail', {'id': row['id']})
                if isinstance(detail.get('pois'), list):
                    detail = next((p for p in detail['pois'] if isinstance(p, dict) and p.get('id') == row['id']), {})
                row.update(detail)
            city = row.get('cityname') or row.get('city')
            if not city and city_key(destination) in {'北京', '上海', '天津', '重庆'}:
                city = row.get('pname') or row.get('province')
            if city_key(city) != city_key(destination) or not coordinate(row.get('location')):
                continue
            return dict(id=stop['id'], name=row['name'], requested_name=name, poi_id=row.get('id', ''),
                        address=row.get('address') if isinstance(row.get('address'), str) else '',
                        city=destination, location=coordinate(row['location']), source='amap_mcp',
                        district=row.get('adname'), adcode=row.get('adcode'), typecode=row.get('typecode'),
                        business_area=row.get('business_area') or row.get('businessarea') or row.get('businessArea'))
        return None

    async def locate_attraction(self, city, name, address=''):
        """Resolve scoped tourism POIs using discovered MCP tools, without routes."""
        status, notice = readiness(self.config, 'amap_metro')
        result = dict(status=status, notice=notice, city=city, candidates=[],
                      source='amap_mcp', coordinate_system='GCJ-02')
        if status != 'configured':
            return result
        cfg = service_config(self.config, 'amap_metro')
        def normalize(value):
            return re.sub(r'[\s·（）()\-]', '', value or '').removesuffix('市').lower()
        def text(value):
            return value if isinstance(value, str) else ''
        try:
            async with asyncio.timeout(self.config.mcp_total_timeout_seconds):
                async with self.gateway.connector(cfg) as session:
                    tools = await self.gateway._tools(session, cfg)
                    data = await self._call(session, cfg, tools, 'maps_text_search',
                                            dict(keywords=name.strip(), city=city, citylimit=True))
                    raw = [row for row in data.get('pois', []) if isinstance(row, dict) and text(row.get('name'))]
                    if not re.search(r'地铁|公交|火车|高铁|车站|站点|码头|机场|停车', name):
                        raw = [row for row in raw if not str(row.get('typecode', '')).startswith('15')
                               and not re.search(r'公交站|地铁站|停车场|售票处|游客中心', row['name'])]
                    raw.sort(key=lambda row: (normalize(row['name']) != normalize(name),
                                              not (address and normalize(address) in normalize(text(row.get('address'))))))
                    exact = [row for row in raw if normalize(row['name']) == normalize(name)]
                    raw = exact or raw
                    seen = set()
                    for search_row in raw[:3]:
                        row = dict(search_row)
                        # Official text search omits coordinates; detail provides the real city and location.
                        if row.get('id') and (not coordinate(row.get('location')) or not (row.get('cityname') or row.get('city'))):
                            detail = await self._call(session, cfg, tools, 'maps_search_detail', {'id': row['id']})
                            if isinstance(detail.get('pois'), list):
                                detail = next((p for p in detail['pois'] if isinstance(p, dict)), {})
                            row.update(detail)
                        located_city = text(row.get('cityname')) or text(row.get('city'))
                        # Municipalities may be returned as province rather than city.
                        if not located_city and normalize(city) in {'北京', '上海', '天津', '重庆'}:
                            located_city = text(row.get('pname')) or text(row.get('province'))
                        location = coordinate(row.get('location'))
                        if normalize(located_city) != normalize(city) or not location or row.get('id') in seen:
                            continue
                        seen.add(row.get('id'))
                        result['candidates'].append(dict(poi_id=text(row.get('id')), name=text(row.get('name')),
                            city=city, address=text(row.get('address')), district=text(row.get('adname')),
                            longitude=location[0], latitude=location[1]))
                    # Prefer a unique address match, otherwise let staff distinguish same-name POIs.
                    result['candidates'].sort(key=lambda row: (normalize(row['name']) != normalize(name),
                        not (address and normalize(address) in normalize(row['address']))))
            result.update(status='available' if result['candidates'] else 'no_result',
                          notice='已获取高德地图真实位置' if result['candidates'] else '未找到本市匹配景点，请补充准确名称或地址后重新定位')
        except Exception:
            result.update(status='unavailable', candidates=[], notice='高德定位暂时不可用，请稍后重试；已填写的景点资料可先保存')
        return result

    async def map_data(self, destination, stops, mode='公共交通', with_routes=True, with_areas=False, travel_date=None):
        status, notice = readiness(self.config, 'amap_metro')
        result = dict(status=status, notice=notice, source='amap_mcp', coordinate_system='GCJ-02',
                      destination=destination, points=[], routes=[], unresolved=[],
                      fetched_at=datetime.now(UTC).isoformat())
        for stop in stops:
            if stop.get('_verified_city') == destination and (point := coordinate(stop.get('location'))):
                result['points'].append(dict(id=stop['id'],name=stop['name'],requested_name=stop['name'],
                    address=stop.get('address',''),city=destination,poi_id=stop.get('poi_id',''),
                    location=point,source=stop.get('location_source','database'),
                    **{key: stop[key] for key in ('district', 'adcode', 'typecode', 'business_area') if stop.get(key)}))
        if status != 'configured':
            resolved = {row['id'] for row in result['points']}
            result['unresolved'] = [row['id'] for row in stops if row['id'] not in resolved]
            if result['points']:
                result.update(status='partial',notice=notice+'；已有地点可展示，尚未获取真实交通线路')
                if with_routes:
                    await self._complete_routes(result,stops,destination,mode,travel_date)
            return result
        cfg = service_config(self.config, 'amap_metro')
        try:
            if with_routes or len(result['points']) < len(stops):
                async with asyncio.timeout(self.config.mcp_total_timeout_seconds):
                    async with self.gateway.connector(cfg) as session:
                        await self._resolve_map_data(session, cfg, result, destination, stops, mode, with_routes, travel_date)
            else:
                result.update(status='available' if result['points'] else 'no_result',
                              notice='已复用本市已核验的地点坐标' if result['points'] else '没有待定位地点')
            if result['status'] == 'configured':
                result.update(status=('partial' if result['unresolved'] else 'available') if result['points'] else 'no_result',
                              notice='已取得高德真实地点；未返回的路线不作导航展示' if result['points'] else '高德未匹配到地点，请核对城市和景点名称')
            if any(p.get('matched_primary') for p in result['points']):
                result['notice'] += '；组合名称仅定位首个景点，建议拆分为单个景点'
        except Exception:
            result.update(status='partial' if result['points'] else 'unavailable',
                          notice='高德查询部分完成，其余请求超时或不可用' if result['points'] else '高德 MCP 查询失败，请检查 Web服务 Key、服务权限和网络')
        found = {row['id'] for row in result['points']}
        result['unresolved'] = [row['id'] for row in stops if row['id'] not in found]
        if with_areas:
            catalogue_points = [{'id': row['id'], 'location': point} for row in stops
                                if row['id'] not in found and row.get('coordinate_system') in ('GCJ02', 'GCJ-02')
                                and (point := coordinate([row.get('longitude'), row.get('latitude')]))]
            await self._complete_areas(destination, [*result['points'], *catalogue_points])
            result['catalogue_areas'] = [point for point in catalogue_points if point.get('area_source')]
        if with_routes:
            await self._complete_routes(result,stops,destination,mode,travel_date)
            if result['routes']:
                result['notice'] = '已取得实际交通线路；缺少线路的路段不连线，不能作为导航依据'
        return result

    async def _resolve_map_data(self, session, cfg, result, destination, stops, mode, with_routes, travel_date=None):
        tools = await self.gateway._tools(session, cfg)
        # Limit concurrent calls even for a 24-attraction planning task.
        semaphore = asyncio.Semaphore(3)
        resolved = {point['id'] for point in result['points']}
        async def locate(stop):
            if stop['id'] in resolved:
                return
            async with semaphore:
                try:
                    point = await self._locate(session, cfg, tools, destination, stop)
                    if point:
                        result['points'].append(point)
                    else:
                        result['unresolved'].append(stop['id'])
                except Exception:
                    result['unresolved'].append(stop['id'])
        await asyncio.gather(*(locate(stop) for stop in stops))
        order = {row['id']: i for i, row in enumerate(stops)}
        result['points'].sort(key=lambda row: order[row['id']])
        if with_routes:
            by_id = {row['id']: row for row in result['points']}
            async def leg(left, right):
                if left['id'] not in by_id or right['id'] not in by_id:
                    return
                async with semaphore:
                    try:
                        a, b = by_id[left['id']], by_id[right['id']]
                        name = {
                            '步行': 'maps_direction_walking',
                            '驾车': 'maps_direction_driving',
                            '打车': 'maps_direction_driving',
                        }.get(mode, 'maps_direction_transit_integrated')
                        data = await self._call(session, cfg, tools, name,
                            dict(origin=','.join(map(str, a['location'])), destination=','.join(map(str, b['location'])),
                                 city=a['city'], cityd=b['city'],
                                 **({'date': travel_date} if travel_date and name == 'maps_direction_transit_integrated' else {})))
                        route = route_details(data)
                        if route:
                            route.update({'from': left['id'], 'to': right['id'], 'mode': mode})
                            result['routes'].append(route)
                            # Geometry may time out after the route and duration arrive.
                            if not route['paths']:
                                route['paths'] = await self._route_geometry(','.join(map(str, a['location'])),
                                    ','.join(map(str, b['location'])), a['city'], mode)
                                if route['paths']:
                                    route['geometry_source'] = 'amap_webservice'
                    except Exception:
                        pass
            await asyncio.gather(*(leg(a, b) for a, b in zip(stops, stops[1:])))
