"""基于美团和高德的酒店查找、定位与比较接口。"""
from datetime import date, datetime, timedelta
from typing import Protocol
from zoneinfo import ZoneInfo
from app.agents.tools.hotel_pricing import estimate_stay
from app.agents.tools.meituan_hotel_mcp import MeituanHotelTool
from app.agents.tools.transport_tools import _haversine
from app.agents.services.observations import evidence_is_current
from app.core.agent_policy import execution_policy


def hotel_cache_key(requirements):
    return tuple(requirements.get(key, '') for key in ('destination', 'departure', 'days', 'people',
        'budget', 'accommodation_preference', 'notes'))


def valid_hotel_search(report, requirements, ttl):
    if not report or not report.get('hotels') or not evidence_is_current(report.get('fetched_at'), ttl):
        return False
    latest = max(datetime.now(ZoneInfo('Asia/Shanghai')).date(),
        date.fromisoformat(requirements['departure']) + timedelta(days=max(0, requirements['days']-2)))
    try:
        return all(date.fromisoformat(row['valid_until']) >= latest for row in report['hotels'])
    except (ValueError, TypeError, KeyError):
        return False


class HotelTools(Protocol):
    async def search_hotels(self, requirements: dict) -> dict: ...
    async def get_hotel_detail(self, hotel_id: str) -> dict: ...
    async def get_hotel_location(self, hotel: dict) -> dict: ...
    async def compare_hotels(self, hotels: list[dict], attractions: list[dict]) -> list[dict]: ...
    def estimate_accommodation_cost(self, hotel: dict, requirements: dict) -> dict | None: ...


class ProjectHotelTools:
    """查询实际套餐和兴趣点坐标。查询到的库存不能当作已完成预订。"""

    def __init__(self, gateway=None, prefetched_search=None):
        self.gateway = gateway
        self.prefetched_search = prefetched_search
        self._hotels = {}

    async def search_hotels(self, requirements: dict) -> dict:
        if self.prefetched_search is not None:
            result = self.prefetched_search
            self._hotels.update({row['id']: row for row in result.get('hotels', [])})
            return result
        if not self.gateway or requirements.get('days', 1) <= 1:
            return {'status': 'unavailable', 'hotels': [], 'source': 'unknown',
                    'notice': '未配置酒店查询，或本行程无需住宿。'}
        result = await MeituanHotelTool(self.gateway).query(requirements)
        for row in result.get('hotels', []):
            self._hotels[row['id']] = row
        return result

    async def scoped_search(self, requirements, cache):
        key = hotel_cache_key(requirements)
        previous = cache.get(key) or {}
        if valid_hotel_search(previous, requirements, execution_policy.get().hotel_quote_ttl_seconds):
            self.prefetched_search = previous
        result = await self.search_hotels(requirements)
        if result.get('hotels'):
            cache[key] = result
        self.prefetched_search = result
        return result

    async def get_hotel_detail(self, hotel_id: str) -> dict:
        row = self._hotels.get(hotel_id)
        if not row:
            return {'status': 'unknown', 'hotel_id': hotel_id}
        return {'status': 'verified_package_reference', 'hotel': dict(row),
                'inventory_status': 'unknown', 'bookable': False}

    async def get_hotel_location(self, hotel: dict) -> dict:
        if hotel.get('longitude') is not None and hotel.get('latitude') is not None:
            return {'longitude': hotel['longitude'], 'latitude': hotel['latitude'],
                    'address': hotel.get('address', ''), 'source': hotel.get('source', 'meituan_hotel'),
                    'location_source': 'meituan_hotel', 'fetched_at': hotel.get('fetched_at')}
        if not self.gateway:
            return {'longitude': None, 'latitude': None, 'address': hotel.get('address', ''),
                    'location_source': 'unknown'}
        from app.services.amap_service import AMapService
        city = hotel.get('city', '')
        result = await AMapService(self.gateway).locate_attraction(city, hotel.get('name', ''), hotel.get('address', ''))
        candidate = next(iter(result.get('candidates', [])), None)
        if not candidate:
            return {'longitude': None, 'latitude': None, 'address': hotel.get('address', ''),
                    'location_source': 'unknown', 'notice': result.get('notice', '')}
        return {'longitude': candidate['longitude'], 'latitude': candidate['latitude'],
                'address': candidate.get('address', hotel.get('address', '')),
                'location_source': 'amap_mcp', 'poi_id': candidate.get('poi_id'),
                'fetched_at': result.get('fetched_at')}

    async def compare_hotels(self, hotels: list[dict], attractions: list[dict]) -> list[dict]:
        import asyncio
        locations = await asyncio.gather(*(self.get_hotel_location(hotel) for hotel in hotels))
        output = []
        for hotel, hotel_location in zip(hotels, locations):
            distances = {}
            for attraction in attractions:
                ident = str(attraction.get('attraction_id') or attraction.get('id') or attraction.get('attraction_name') or attraction.get('name'))
                hotel_point = _coordinate(hotel_location)
                attraction_point = _attraction_coordinate(attraction)
                distances[ident] = round(_haversine(hotel_point, attraction_point), 2) if hotel_point and attraction_point else None
            known = [value for value in distances.values() if value is not None]
            if hotel_location.get('location_source') == 'amap_mcp' and known:
                nearest = min(known)
                if nearest < 1:
                    access = f'高德坐标显示距至少一个主要景点约 {nearest:.2f} 公里（直线距离）；公共交通路线未核实。'
                elif nearest < 3:
                    access = f'距最近主要景点约 {nearest:.2f} 公里（直线距离）；实际路程与交通耗时未核实。'
                else:
                    access = f'距最近主要景点约 {nearest:.2f} 公里（直线距离），建议优先核实接驳交通。'
                access_source = 'planning_estimate'
            else:
                access = '酒店或景点坐标不完整，位置便利程度未知。'
                access_source = 'unknown'
            output.append({**hotel, 'location_info': hotel_location,
                           'distance_to_attractions': distances,
                           'transport_accessibility': access,
                           'transport_accessibility_source': access_source})
        return output

    def estimate_accommodation_cost(self, hotel: dict, requirements: dict) -> dict | None:
        return estimate_stay(hotel, requirements)


def _coordinate(value):
    try:
        lng, lat = float(value['longitude']), float(value['latitude'])
        if -180 <= lng <= 180 and -90 <= lat <= 90:
            return lng, lat
    except (KeyError, TypeError, ValueError):
        pass
    return None


def _attraction_coordinate(value):
    location = value.get('location')
    if isinstance(location, dict):
        return _coordinate(location)
    if isinstance(location, (list, tuple)) and len(location) == 2:
        try:
            return float(location[0]), float(location[1])
        except (TypeError, ValueError):
            return None
    if value.get('longitude') is not None and value.get('latitude') is not None:
        return _coordinate(value)
    return None


