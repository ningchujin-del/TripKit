"""附近餐饮查询能力，封装供应商协议、坐标顺序和字段。"""
import asyncio
import hashlib
import json
import re

from app.services.geography import CATALOG


_FIELD = re.compile(r'^(地址|评分|价格|菜系|距离)\s*[:：]\s*(.*)$')


def _food_location(location):
    pair = re.fullmatch(r'\s*(-?\d+(?:\.\d+)?)\s*,\s*(-?\d+(?:\.\d+)?)\s*', location)
    if not pair:
        return location
    longitude, latitude = map(float, pair.groups())
    return f'{latitude:.4f},{longitude:.4f}'


def _number(value):
    match = re.fullmatch(r'(?:人均\s*)?[¥￥]?\s*(\d{1,6}(?:\.\d{1,2})?)\s*(?:元(?:/人)?)?', value)
    return float(match[1]) if match else None


def parse_restaurants(text, city, source_detail, fetched_at):
    if text.lstrip().startswith('{'):
        try:
            data = json.loads(text)
        except ValueError:
            return []
        text = next((data[key] for key in ('result', 'text', 'content') if isinstance(data.get(key), str)), '')
    rows = []
    for block in re.split(r'\n(?=\s*\d+[.、])', text):
        lines = [line.strip() for line in block.splitlines() if line.strip()]
        if not lines or not re.match(r'^\d+[.、]', lines[0]):
            continue
        name = re.sub(r'^\d+[.、]\s*', '', lines[0]).strip()
        fields = {match[1]: match[2].strip() for line in lines[1:] if (match := _FIELD.match(line))}
        address = fields.get('地址', '')
        if not name or not address or any(place in address and place.removesuffix('市') not in city
                                         for place in CATALOG if len(place) >= 2):
            continue
        price = _number(fields.get('价格', ''))
        distance = re.fullmatch(r'(\d+(?:\.\d+)?)\s*(公里|千米|km|米|m)?', fields.get('距离', ''), re.I)
        meters = float(distance[1]) * (1000 if (distance[2] or '').lower() in ('公里', '千米', 'km') else 1) if distance else None
        identity = hashlib.sha256((name+'|'+address).encode()).hexdigest()[:24]
        rows.append({
            'restaurant_id': f'dining-{identity}', 'restaurant_name': name[:200],
            'food_type': fields.get('菜系', '')[:100], 'signature_dishes': [],
            'average_cost': price, 'average_cost_source': 'verified_record' if price is not None else 'unknown',
            'location': address[:400], 'current_open_status': 'unknown', 'business_hours': None,
            'source': 'travel_food_mcp', 'source_detail': source_detail, 'fetched_at': fetched_at,
            'rating': _number(fields.get('评分', '')), 'distance_m': meters or None,
        })
    return rows


class DiningSearch:
    """通过已注册的 MCP 执行器查询可信路线地标附近的餐饮。"""
    capability = 'dining.nearby'

    def __init__(self, gateway, policy):
        self.gateway = gateway
        self.policy = policy

    async def search(self, city, anchors):
        from app.agents.tools.tool_registry import scoped_travel_tool
        if not scoped_travel_tool('travel_food', {'city': city}):
            return [], ['out_of_scope']
        attempts = []
        for anchor in anchors[:self.policy.max_location_attempts]:
            arguments = {'location': _food_location(anchor), 'keyword': '美食',
                         'radius': self.policy.search_radius_m, 'map_platforms': ['amap']}
            try:
                async with asyncio.timeout(self.policy.lookup_timeout/self.policy.max_location_attempts):
                    report = await self.gateway.call_read('travel_food', 'search_map_poi', arguments)
            except TimeoutError:
                attempts.append('timeout')
                continue
            status = report.get('status')
            attempts.append(report.get('error_code') or status or 'unavailable')
            if status != 'available':
                continue
            rows = [row for item in report.get('responses', []) if item.get('tool') == 'search_map_poi'
                    for row in parse_restaurants(item.get('text') or '', city, item['tool'], report.get('fetched_at'))
                    if row['distance_m'] is None or row['distance_m'] <= self.policy.search_radius_m]
            if rows:
                return rows, attempts
            attempts[-1] = 'no_result'
        return [], attempts
