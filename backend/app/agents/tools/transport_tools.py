"""统一查询路线，并为交通费用标明估算依据。"""
import asyncio
from math import asin, cos, radians, sin, sqrt
from typing import Protocol
from app.core.agent_policy import cost_policy


class TransportTools(Protocol):
    async def search_route(self, origin: dict, destination: dict, city: str,
                           mode: str) -> dict: ...
    async def get_distance(self, origin: dict, destination: dict, city: str) -> dict: ...
    async def get_travel_duration(self, origin: dict, destination: dict, city: str,
                                  mode: str) -> dict: ...
    async def compare_transport_modes(self, origin: dict, destination: dict,
                                      city: str) -> list[dict]: ...
    def estimate_transport_cost(self, distance_km: float, mode: str,
                                people: int = 1) -> dict: ...


class ProjectTransportTools:
    """高德只读路线适配器，显式标记估算数据。"""

    MODES = ('公交/地铁', '步行', '打车', '自驾')

    def __init__(self, amap_gateway=None, preferred_mode=''):
        self.amap_gateway = amap_gateway
        self.preferred_mode = preferred_mode or ''
        self._query_slots = asyncio.Semaphore(4)

    async def search_route(self, origin, destination, city, mode):
        if not self.amap_gateway:
            return {'status': 'unavailable', 'source': 'unknown', 'routes': []}
        from app.services.amap_service import AMapService
        places = []
        for ident, row in (('origin', origin), ('destination', destination)):
            point = _coord(row) if row.get('city') == city else None
            place = {'id': ident, 'name': row.get('name', ''), 'address': row.get('address', '')}
            if point:
                place.update(location=point, _verified_city=city)
            places.append(place)
        async with self._query_slots:
            result = await AMapService(self.amap_gateway).map_data(city, places,
                mode='步行' if mode == '步行' else '驾车' if mode in ('自驾', '打车') else '公共交通',
                with_routes=True, travel_date=origin.get('date'))
        routes = []
        for row in result.get('routes', []):
            if row.get('from') == 'origin' and row.get('to') == 'destination':
                routes.append({**row, 'source': 'amap_mcp', 'fetched_at': result.get('fetched_at')})
        return {'status': result.get('status', 'unavailable'), 'source': 'amap_mcp' if routes else 'unknown',
                'routes': routes, 'notice': result.get('notice', ''), 'fetched_at': result.get('fetched_at')}

    async def get_distance(self, origin, destination, city):
        a, b = _coord(origin), _coord(destination)
        if a and b:
            return {'distance_km': round(_haversine(a, b), 2), 'source': 'planning_estimate',
                    'notice': '按景点坐标计算直线距离，不代表道路里程'}
        return {'distance_km': None, 'source': 'unknown'}

    async def get_travel_duration(self, origin, destination, city, mode):
        result = await self.search_route(origin, destination, city, mode)
        route = result['routes'][0] if result.get('routes') else None
        return {'duration_minutes': route.get('minutes') if route else None,
                'distance_km': route.get('distance_m')/1000 if route and route.get('distance_m') is not None else None,
                'source': 'amap_mcp' if route else 'unknown', 'fetched_at': result.get('fetched_at'),
                'description': route.get('summary', '') if route else result.get('notice', '')}

    async def compare_transport_modes(self, origin, destination, city):
        preference = self.preferred_mode.casefold()
        if any(word in preference for word in ('步行', 'walking')):
            modes = ('步行',)
        elif any(word in preference for word in ('打车', '出租', '驾车', '自驾', '开车')):
            modes = ('打车' if any(word in preference for word in ('打车', '出租')) else '自驾',)
        else:
            modes = ('公交/地铁',)
        results = await asyncio.gather(*(self.search_route(origin, destination, city, mode)
                                         for mode in modes))
        options = []
        for mode, result in zip(modes, results):
            route = result['routes'][0] if result.get('routes') else None
            if not route:
                continue
            distance_km = route.get('distance_m')/1000 if route.get('distance_m') is not None else None
            options.append({
                'transport_mode': mode,
                'distance_km': distance_km,
                'duration_minutes': route.get('minutes'),
                'estimated_cost_cny': None,
                'route_description': route.get('summary') or f"高德返回{mode}路线",
                'source': 'amap_mcp', 'distance_source': 'amap_mcp' if distance_km is not None else 'unknown',
                'duration_source': 'amap_mcp' if route.get('minutes') is not None else 'unknown',
                'cost_source': 'unknown', 'fetched_at': result.get('fetched_at'),
            })
        # 项目接入的高德 MCP 响应不包含出租车价格，根据实际或估算的道路距离推算费用并标记为估算。
        road = next((row for row in options if row['transport_mode'] == '自驾'), None)
        if road and road['distance_km'] is not None:
            options.append({
                'transport_mode': '打车', 'distance_km': road['distance_km'],
                'duration_minutes': road['duration_minutes'],
                'estimated_cost_cny': self.estimate_transport_cost(road['distance_km'], '打车')['cost_cny'],
                'route_description': '采用高德驾车路线距离，车费为本地估算公式，不是平台实时报价。',
                'source': 'planning_estimate', 'distance_source': road.get('distance_source', 'amap_mcp'),
                'duration_source': road.get('duration_source', 'unknown'),
                'cost_source': 'planning_estimate', 'fetched_at': road.get('fetched_at'),
                'cost_formula': self.estimate_transport_cost(road['distance_km'], '打车').get('formula', ''),
            })
        return options

    def estimate_transport_cost(self, distance_km, mode, people=1):
        policy = cost_policy.get()
        if mode in ('公交/地铁', '公交', '地铁'):
            base, cap = policy.public_fare_base_cny, policy.public_fare_cap_cny
            km, rate = policy.public_fare_base_km, policy.public_fare_per_km
            cost, basis = min(cap, base+max(0., distance_km-km)*rate), '按城市公共交通普通单程参考估算'
            formula = f'min({cap:g}, {base:g} + max(0, {distance_km:g} - {km:g}) × {rate:g}) × {max(1,people)}'
        elif mode in ('打车', '出租车'):
            base, km, rate = policy.taxi_base_cny, policy.taxi_base_km, policy.taxi_per_km
            cost, basis = base+max(0., distance_km-km)*rate, '按估算起步价及里程单价计算，未计拥堵、夜间和附加费'
            formula = f'({base:g} + max(0, {distance_km:g} - {km:g}) × {rate:g}) × {max(1,people)}'
        elif mode in ('自驾', '驾车'):
            rate = policy.driving_per_km
            cost, basis = distance_km*rate, '按燃油/能耗参考值估算，不含停车、过路费和车辆折旧'
            formula = f'{distance_km:g} × {rate:g} × {max(1,people)}'
        elif mode == '步行':
            cost, basis = 0., '步行无直接交通费估算'
            formula = '0（步行直接交通费估算）'
        else:
            return {'cost_cny': None, 'source': 'unknown', 'basis': '暂无可靠费用依据'}
        return {'cost_cny': round(cost*max(1, people), 2), 'source': 'planning_estimate', 'basis': basis, 'formula':formula}


def _coord(value):
    location = value.get('location')
    if isinstance(location, (tuple, list)) and len(location) == 2:
        try:
            return float(location[0]), float(location[1])
        except (TypeError, ValueError):
            return None
    return None


def _haversine(left, right):
    lng1, lat1, lng2, lat2 = map(radians, (*left, *right))
    dlat, dlng = lat2-lat1, lng2-lng1
    h = sin(dlat/2)**2 + cos(lat1)*cos(lat2)*sin(dlng/2)**2
    return 6371*2*asin(sqrt(h))
