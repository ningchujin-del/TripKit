"""面向后台授权城市的地理定位适配器。"""
import re
import unicodedata

from pydantic import SecretStr

from app.agents.tools.mcp_gateway import MCPGateway, secret
from app.services.amap_service import AMapService
from app.services.attraction_identity import normalize


def street_number(address):
    text = re.sub(r'\s+', '', unicodedata.normalize('NFKC', address or '')).casefold()
    match = re.search(r'([\u4e00-\u9fffA-Za-z]{2,40}(?:大道|大街|路|街|巷))(\d+)(?:-(\d+))?号', text)
    if not match:
        return None
    road = re.split(r'区|县|街道|社区', match[1])[-1]
    return road, int(match[2]), int(match[3] or match[2])


def choose_location(item, points):
    if len(points) == 1:
        return points[0]
    wanted = street_number(item['address'])
    if not wanted:
        return None
    matches = []
    for point in points:
        actual = street_number(point.get('address', ''))
        if actual and wanted[0] == actual[0] and max(wanted[1], actual[1]) <= min(wanted[2], actual[2]):
            matches.append(point)
    if len(matches) == 1:
        return matches[0]

    # Prefer the main attraction when the street and house number match.
    def rank(point):
        suffixes = re.findall(r'东区|西区|南区|北区|一期|二期|入口|出口|[东西南北]门', point['name'])
        return (sum(s not in item['name'] for s in suffixes), abs(len(normalize(point['name']))-len(normalize(item['name']))))

    ranked = sorted(matches, key=rank)
    if ranked and (len(ranked) == 1 or rank(ranked[0]) < rank(ranked[1])):
        return ranked[0]
    return None


class AdminLocationTool:
    def __init__(self, config):
        self.config = config

    async def locate(self, city, name, address):
        primary = self.config.model_copy(update={
            'mcp_total_timeout_seconds': min(8, self.config.mcp_total_timeout_seconds)})
        preferred = secret(primary.admin_amap_mcp_url)
        providers = [(AMapService(MCPGateway(primary), prefer_web=True), '高德地图 MCP')]
        if preferred:
            hosted = primary.model_copy(update={
                'amap_metro_mcp_url': SecretStr(preferred), 'amap_metro_mcp_transport': 'streamable_http',
                'amap_metro_mcp_api_key': primary.modelscope_api_token,
                'amap_metro_mcp_auth': 'bearer' if secret(primary.modelscope_api_token) else 'none',
                'amap_metro_mcp_tools': 'maps_text_search,maps_search_detail,maps_geo',
            })
            providers.append((AMapService(MCPGateway(hosted)), '魔搭社区 · 高德地图 MCP'))
        if address:
            for service, _ in providers:
                points = await service.geocode_attraction(city, name, address)
                if points:
                    return dict(status='available', notice='已从高德地图解析详细地址', city=city,
                                candidates=points, source='amap_geocode', coordinate_system='GCJ-02',
                                provider='高德地图地址解析', attempts=[])
        if not name:
            return dict(status='no_result', notice='未找到本市详细地址，请核对区、街道和门牌号',
                        city=city, candidates=[], coordinate_system='GCJ-02', attempts=[])
        attempts, best = [], None
        for service, label in providers:
            result = await service.locate_attraction(city, name, address)
            attempts.append({'source': label, 'status': result['status'], 'fetched_at': result.get('fetched_at')})
            if result.get('candidates') or best is None or result['status'] == 'no_result':
                best = {**result, 'provider': label}
            if result.get('candidates'):
                break
        return {**best, 'attempts': attempts}
