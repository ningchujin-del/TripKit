"""通过已授权的工具为交通概览节点提供查询结果。"""
import asyncio

from app.agents.services.model_adapter import deadline_remaining
from app.agents.services.observations import evidence_is_current
from app.agents.tools.mcp_gateway import MCPGateway, report
from app.agents.tools.rail_planning_mcp import query_rail, rail_plan
from app.core.agent_policy import execution_policy


def rail_query_key(requirements):
    return tuple(requirements.get(field) for field in ('origin', 'destination', 'departure', 'days'))


async def transport_evidence(gateway, requirements, destination, cache, *, remembered=None):
    if not gateway:
        return {}, {}
    if isinstance(gateway, MCPGateway):
        locations = destination.get('map_data') or {}
        amap = report(gateway.config, 'amap_metro', status=locations.get('status', 'no_result'),
                      notice=locations.get('notice', '尚未取得地图地点'))
        if locations.get('fetched_at'):
            amap['fetched_at'] = locations['fetched_at']
        if places := locations.get('points'):
            amap['responses'] = [{'tool': 'scenic_locations', 'text': gateway.clean(places)}]
        key = rail_query_key(requirements)
        if remembered:
            return {'amap_metro': amap, 'rail_12306': {key: value for key, value in remembered.items()
                if key in ('status', 'notice', 'source', 'fetched_at')}}, remembered
        rail = cache.get(key)
        if not rail or not evidence_is_current(rail.get('fetched_at'), execution_policy.get().route_quote_ttl_seconds):
            remaining = deadline_remaining()
            try:
                async with asyncio.timeout(None if remaining is None else max(.02, remaining-1)):
                    rail = await query_rail(gateway, requirements)
            except TimeoutError:
                rail = {**report(gateway.config, 'rail_12306', 'unavailable',
                    '12306 查询超时，请核实乘车日期、车站、车次、票价和余票。'), 'error_code': 'timeout'}
            if rail.get('status') == 'skipped' or rail_plan(rail, requirements)['options']:
                cache[key] = rail
    else:
        points = [{key: row.get(key) for key in ('name', 'address', 'area')}
                  for row in destination.get('attractions', [])[:8]]
        amap, rail = await asyncio.gather(gateway.query('amap_metro', requirements, points),
                                        gateway.query('rail_12306', requirements))
    train_plan = rail_plan(rail, requirements)
    train_plan['options'] = train_plan.get('options', [])[:3]
    return {'amap_metro': amap, 'rail_12306': rail}, train_plan
