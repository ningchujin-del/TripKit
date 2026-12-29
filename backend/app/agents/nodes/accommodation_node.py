"""将酒店智能体的结果适配到现有预算流程。"""
from app.agents.services.ticket_evidence import ticket_price
from app.agents.contract import AgentExecutionError
from app.agents.services.hotel_selection import HotelSelectionService
from app.agents.provider import AgentError
from app.agents.schemas.destination import (
    AttractionResearchItem, DestinationResearchResult, LocationInfo, SourceReference,
)
from app.agents.state import AccommodationResult
from app.agents.tools.hotel_tools import ProjectHotelTools, hotel_cache_key
from app.core.agent_policy import cost_policy
from app.agents.memory.conversation_memory import task_memory


def _destination_result(state):
    rows, sources = [], state.get('knowledge', {}).get('sources', [])
    for row in state.get('destination', {}).get('attractions', []):
        point = row.get('location')
        if not isinstance(point, (list, tuple)):
            point = [row.get('longitude'), row.get('latitude')]
        if len(point) != 2:
            point = [None, None]
        refs = [SourceReference(source_type='verified_search' if source.get('kind') == 'tool_attraction' else 'pgvector', title=source.get('title', ''),
            citation=source.get('citation', ''), freshness='historical') for source in sources
            if source.get('attraction_id') == row.get('attraction_id') and source.get('citation')]
        rows.append(AttractionResearchItem(
            attraction_id=str(row.get('attraction_id') or row['id']),
            attraction_name=row['name'], description=row.get('description') or None,
            description_origin='verified_record' if refs else 'unknown',
            category=row.get('category'),
            location=LocationInfo(address=row.get('address', ''), longitude=point[0], latitude=point[1],
                coordinate_system=row.get('coordinate_system', 'GCJ02'),
                source_type='amap_mcp' if row.get('location_source') == 'amap_mcp' else 'pgvector' if point[0] is not None else 'unknown'),
            ticket_price=ticket_price(row)[0],
            ticket_price_status=ticket_price(row)[1],
            opening_hours=row.get('opening_hours') or None,
            opening_hours_status='verified_record' if row.get('opening_hours') else 'unknown',
            recommended_duration=row.get('duration_minutes'),
            recommended_duration_origin='model_estimate' if row.get('duration_source') == 'planning_suggestion' else 'unknown',
            suitable_for=[], popularity=None, recommendation_score=50,
            source=refs,
        ))
    return DestinationResearchResult(destination=state['requirements']['destination'],
        status='partial' if rows else 'unavailable', attractions=rows,
        data_notice='来自当前已验证的目的地景点资料。')


async def accommodation(state, runtime):
    req = state['requirements']
    sources = {}
    hotels = []
    hotel_tools = ProjectHotelTools(runtime.mcp)
    if req['days'] > 1 and runtime.mcp and hasattr(runtime.mcp, 'call_read'):
        if state.get('hotel_memory_search'):
            runtime.hotel_queries[hotel_cache_key(req)] = state['hotel_memory_search']
        search = await hotel_tools.scoped_search(req, runtime.hotel_queries)
        sources = {search.get('service', 'lodging'): search}
        hotels = search.get('hotels', [])

    query_status = {name: {k: v for k, v in result.items()
                           if k not in ('responses', 'hotels', 'tools')}
                    for name, result in sources.items()}
    try:
        result = await HotelSelectionService(runtime.model, hotel_tools).execute({
            'travel_requirements': {
                'destination': req['destination'],
                'departure_city': req.get('origin') or None,
                'travel_date': req['departure'], 'travel_days': req['days'],
                'traveler_count': req['people'], 'total_budget': req['budget']*req['people'],
                'per_person_budget': req['budget'], 'interests': req.get('interests', []),
                'travel_style': req.get('pace', ''),
                'accommodation_preference': req.get('accommodation_preference') or
                    task_memory(state, 'accommodation').get('saved_preferences', {}).get('accommodation_preference', ''),
                'special_requirements': [req.get('notes', '')] if req.get('notes') else [],
            },
            'destination_info': _destination_result(state),
            'user_input': req.get('notes', ''),
            'hotel_query_status': query_status,
        })
    except AgentExecutionError as exc:
        raise AgentError(str(exc), code=exc.code, retry_exhausted=exc.retry_exhausted) from exc
    except Exception as exc:
        raise AgentError('住宿方案处理失败，未生成虚构酒店信息',
                         code=getattr(exc, 'code', None) or 'accommodation_failed') from exc

    selected = next((row for row in result.recommendations if row.hotel_id == result.selected_hotel_id), None)
    if selected:
        estimate = selected.stay_estimate or {}
        per_person_night = estimate.get('per_person_night_cny')
        area = selected.location or req['destination']+'住宿区域待定'
        reasons = selected.advantages[:8] or ['来自酒店套餐搜索的候选方案。']
        lodging_type = selected.lodging_tier
        advice = '连续住宿优先采用同一酒店方案；实时库存及指定日期房态未知，出行前需向酒店核实。'
    else:
        estimate, per_person_night = None, None
        area, reasons, lodging_type = req['destination'], ['没有取得可用的酒店参考报价。'], '待确认'
        advice = '未检索到可核验酒店套餐；预算应由住宿估算节点单独处理，房态未知。'

    # 多晚行程需要向预算节点提供正值兜底，相关金额明确标记为规划估算。
    if req['days'] > 1 and (per_person_night is None or per_person_night <= 0):
        per_person_night = cost_policy.get().unquoted_lodging_rate(req['budget'])
        advice += f' 暂按每人每晚 ¥{per_person_night:.2f} 做预算估算，不代表任何酒店报价。'

    legacy = AccommodationResult(
        area=area[:100], reasons=reasons, type=lodging_type[:100],
        per_person_night_cny=per_person_night or 0.,
        advice=advice, selected_hotel_id=result.selected_hotel_id,
    ).model_dump(mode='json')
    compact_hotels = [{key: hotel.get(key) for key in (
        'id', 'name', 'city', 'package_name', 'price_cny', 'package_nights',
        'valid_until', 'source', 'fetched_at', 'price_per_night',
        'stay_estimate', 'within_total_budget', 'room_capacity', 'room_capacity_source')}
        for hotel in hotels]
    compact_recommendations = []
    for row in result.recommendations:
        data = row.model_dump(mode='json')
        compact_recommendations.append({key: data.get(key) for key in (
            'hotel_id', 'hotel_name', 'location', 'price_per_night', 'price_type',
            'package_price', 'package_nights', 'stay_estimate', 'distance_to_attractions',
            'advantages', 'disadvantages', 'lodging_tier', 'source', 'fetched_at', 'notes')})
    legacy.update(
        hotels=compact_hotels, hotel_recommendations=compact_recommendations,
        selected_hotel_id=result.selected_hotel_id, price_calculation=estimate,
        hotel_plan=result.model_dump(mode='json'), mcp_sources=sources,
        inventory_status='unknown', bookable=False,
        price_estimate_source=selected.source if selected else 'planning_estimate',
    )
    if selected:
        legacy['per_person_night_cny'] = selected.stay_estimate['per_person_night_cny'] if selected.stay_estimate else per_person_night
    return {'accommodation': legacy}
