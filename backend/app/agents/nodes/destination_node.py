import asyncio
from copy import deepcopy
from time import perf_counter
from app.core.agent_policy import execution_policy, route_policy
from app.agents.agents.destination_agent import rank_scenic_candidates
from app.agents.services.ticket_evidence import ticket_price
from app.agents.services.observations import record_tool
from .shared import destination_context
from app.agents.tools.mcp_gateway import MCPGateway
from app.services.amap_service import AMapService
from app.agents.provider import AgentError
from app.services.scenic_grounding import grounded_catalog
from app.agents.services.itinerary_rules import main_attraction, planning_area, same_site, site_identity
from app.agents.tools.transport_tools import _haversine
from app.agents.services.model_adapter import deadline_remaining, record_elapsed
from app.agents.services.preference_constraints import excluded_attraction, user_exclusion_text


async def destination(state, runtime):
    catalog = grounded_catalog(state.get('catalog', []), state.get('knowledge'), state['requirements']['destination'])
    change = state.get('itinerary_change') or {}
    excluded_ids = {str(ident) for ident in change.get('excluded_attraction_ids', [])}
    requested_add_names = {str(name).strip() for name in change.get('add_attraction_names', [])}
    excluded_ids.difference_update(str(row['id']) for row in catalog
                                   if str(row.get('name') or '').strip() in requested_add_names)
    catalog = [row for row in catalog if str(row['id']) not in excluded_ids
               and not excluded_attraction(row, user_exclusion_text(state))]
    if not catalog:
        raise AgentError('符合用户排除要求的已核验景点不足，请补充候选或调整要求。',
                         stage='destination', code='replacement_candidates_missing')
    if excluded_ids:
        target_days = set(change.get('replan_days') or range(1, state['requirements']['days']+1))
        prior_days = {row['day']: row for row in (state.get('itinerary') or {}).get('days', [])}
        remaining_main = {
            day_no: sum(not visit.get('is_optional', False)
                        and str(visit.get('attraction_id')) not in excluded_ids
                        for visit in prior_days.get(day_no, {}).get('visits', []))
            for day_no in target_days
        }
        required_new = sum(max(0, route_policy.get().min_main_stops-count) for count in remaining_main.values())
        available_main = sum(main_attraction(row.get('category'), row.get('typecode'), row['name'])
                             for row in catalog)
        if available_main < required_new:
            raise AgentError('按本次替换要求排除原景点后，已核验的新候选不足以安排受影响日期；请调整日期或由管理员完善目的地景点资料。',
                             stage='destination', code='replacement_candidates_missing')
    target = min(len(catalog), min(route_policy.get().candidate_limit, state['requirements']['days']*4+12))
    catalog_view = [{key: row.get(key) for key in
        ('id', 'name', 'address', 'description', 'opening_hours', 'category')}
        for row in catalog[:40]]
    originals = {row['id']: row for row in catalog}
    for row in catalog_view:
        row['ticket_price'], row['ticket_price_status'] = ticket_price(originals[row['id']])
        description = row.get('description') or ''
        row['description'] = description[:60] + ('…' if len(description) > 60 else '')
    model_input = destination_context(state)
    record_tool('knowledge.authorize_candidates', 'available', source='scenic_catalog',
                references=[citation for row in catalog for citation in row.get('citation_ids', [])])
    recovered = False
    try:
        async with asyncio.timeout(execution_policy.get().destination_ranking_timeout):
            selection = await rank_scenic_candidates(runtime.model, state['requirements']['destination'],
                catalog_view, model_input, limit=target)
        recovered = not selection.selected_attraction_ids
    except (AgentError, TimeoutError, ValueError):
        selection = None
        recovered = True
    selected = (selection.selected_attraction_ids if selection and not recovered
                else [row['id'] for row in catalog[:target]])
    estimates = {row.attraction_id: row.estimated_duration_minutes for row in selection.recommendations} if selection else {}
    result = {'advice': selection.rationale if selection and not recovered
              else '按已核验资料顺序保留候选，继续校验行程约束。'}
    allowed = originals
    choices = [
        {**allowed[ident], 'description': allowed[ident].get('description') or '暂无景点简介',
         'duration_minutes': allowed[ident].get('duration_minutes') or estimates.get(ident),
         'duration_source': 'planning_suggestion'} for ident in selected]
    if change.get('replan_days'):
        locked_ids = {visit['attraction_id'] for day in state.get('itinerary', {}).get('days', [])
            if day.get('day') not in change['replan_days'] for visit in day.get('visits', [])}
        old_choices = {row['id']: row for row in state.get('destination', {}).get('attractions', [])}
        selected_ids = {row['id'] for row in choices}
        for ident in locked_ids - selected_ids:
            if str(ident) in excluded_ids:
                raise AgentError('景点排除范围与需要保留的日期冲突，请重新确认调整日期。',
                                 stage='destination', code='replacement_scope_conflict')
            if ident not in allowed:
                raise AgentError('需保留日期的景点资料已失效，请重新规划完整行程')
            choices.append({**old_choices.get(ident, {}), **allowed[ident],
                'description': allowed[ident].get('description') or '暂无景点简介',
                'indoor': allowed[ident].get('indoor'), 'indoor_known': allowed[ident].get('indoor_known', False),
                'duration_source': 'planning_suggestion'})
    if not choices:
        raise AgentError('模型未选择有效的检索景点，未生成攻略，请重试')
    selected_ids = {row['id'] for row in choices}
    for row in catalog:
        if row.get('name') in requested_add_names and row['id'] not in selected_ids:
            description = row.get('description') or '暂无景点简介'
            choices.append({**row, 'description': description})
            selected_ids.add(row['id'])
    for row in catalog:
        if len(choices) >= target:
            break
        if row['id'] not in selected_ids and str(row['id']) not in excluded_ids:
            description = row.get('description') or '暂无景点简介'
            choices.append({**row, 'description': description})
    result['attractions'] = choices
    degraded = ['景点排序暂不可用，已使用核验资料继续规划'] if recovered else []
    city = state['requirements']['destination']
    maps = None
    if isinstance(runtime.mcp, MCPGateway):
        maps = AMapService(runtime.mcp)
        locations = await maps.map_data(city, result['attractions'], with_routes=False, with_areas=True)
        by_id = {row['id']: row for row in locations['points']}
        catalogue_areas = {row['id']: row for row in locations.get('catalogue_areas', [])}
        for attraction in result['attractions']:
            if point := by_id.get(attraction['id']):
                attraction['location'] = point['location']
                attraction['poi_id'] = point['poi_id']
                attraction['location_source'] = 'amap_mcp'
            area_row = point or catalogue_areas.get(attraction['id'], {})
            for field in ('district', 'adcode', 'typecode', 'business_area', 'area_source'):
                if area_row.get(field):
                    attraction[field] = area_row[field]
        result['map_status'] = locations['status']
        result['map_data'] = locations
        await runtime.mcp._event(dict(service='amap_metro', label='高德地图 MCP', **{key: locations[key] for key in ('status', 'notice', 'fetched_at')}))

    async def optional_call(call, limit, message):
        remaining = deadline_remaining()
        timeout = limit if remaining is None else min(limit, remaining - 4)
        started = perf_counter()
        try:
            if timeout <= 0:
                raise TimeoutError()
            async with asyncio.timeout(timeout):
                return await call()
        except Exception:
            degraded.append(message)
            return None
        finally:
            record_elapsed('optional_ms', started)

    async def observe():
        if maps is None:
            return []
        pairs = _nearby_pairs(choices, city, state['requirements']['days'])
        if not pairs:
            return []
        stamp = state['requirements']['departure']
        rows = await optional_call(lambda: maps.check_transit_pairs(city, pairs, travel_date=stamp), 7,
                                   '部分景点交通观察暂缺，行程仍会逐段核对')
        return [{**row, 'date': stamp, 'source': 'amap_mcp', 'status': 'available'} for row in rows or []]

    async def photos():
        loader = getattr(runtime, 'load_scenic_photos', None)
        if loader is None:
            return None
        # 两项补充查询都读取地图坐标。
        # 照片查询完成后才发布副本，使超时不会修改核心事实。
        return await optional_call(lambda: loader(city, deepcopy(choices)), 5,
                                   '景点照片暂缺，未匹配图片的位置使用插画')

    observations, enriched = await asyncio.gather(observe(), photos())
    if maps is not None:
        result['transit_observations'] = observations or []
    if enriched:
        result['attractions'] = enriched
    return {'destination': result, **({'degraded_fields': degraded} if degraded else {})}


def _nearby_pairs(attractions, city, days):
    points = []
    for row in attractions:
        if not main_attraction(row.get('category'), row.get('typecode'), row['name']):
            continue
        area = planning_area(row, city)
        location = row.get('location') or [row.get('longitude'), row.get('latitude')]
        if area and all(value is not None for value in location):
            points.append((area, site_identity(city, row['name'], row.get('poi_id')), {**row, 'location': location}))
    nearest = []
    for area, site, left in points:
        options = []
        for other_area, other_site, right in points:
            if left['id'] == right['id'] or same_site(site, other_site):
                continue
            distance = _haversine(left['location'], right['location'])
            if distance * route_policy.get().screening_detour_factor / route_policy.get().screening_speed_kmh * 60 <= route_policy.get().max_transit_minutes:
                options.append((not area.overlaps(other_area), distance, right))
        options.sort(key=lambda choice: choice[:2])
        nearest.append([(left, right) for _, _, right in options[:2]])
    return [row[rank] for rank in range(2) for row in nearest if len(row) > rank][:min(8, days*2)]
