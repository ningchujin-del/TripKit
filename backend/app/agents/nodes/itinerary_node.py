import asyncio
from copy import deepcopy
from app.agents.services.ticket_evidence import ticket_price
from app.core.agent_policy import cost_policy
from app.agents.services.itinerary_scheduling import ItineraryScheduler
from app.agents.contract import AgentExecutionError
from app.agents.provider import AgentError
from app.agents.schemas.destination import (
    AttractionResearchItem, DestinationResearchResult, LocationInfo, SourceReference,
)
from app.agents.schemas.itinerary import ItineraryPlanResult, TransportToNext
from app.agents.state import Visit, DaySchedule, ItineraryResult
from app.agents.services.destination_weather import DestinationWeather
from app.agents.services.budget_calculation import affordable_accommodation
from app.agents.services.itinerary_rules import current_route_observations, main_attraction, planning_area, route_request_signature
from app.agents.services.model_adapter import deadline_remaining
from app.agents.tools.mcp_gateway import MCPGateway
from app.services.amap_service import AMapService
from app.agents.services.preference_constraints import user_exclusion_text


async def itinerary(state, runtime):
    req = state['requirements']
    from app.agents.services.travel_windows import intercity_plan
    journey = state.get('transport', {}).get('intercity_plan') or intercity_plan(req)
    knowledge_sources = state.get('knowledge', {}).get('sources', [])
    evidence_by_id = {}
    for evidence in knowledge_sources:
        evidence_by_id.setdefault(evidence.get('attraction_id'), []).append(evidence)
    attractions = []
    for row in state['destination']['attractions']:
        row_id = str(row['id'])
        references = [SourceReference(source_type='verified_search' if hit.get('kind') == 'tool_attraction' else 'pgvector', title=hit.get('title', ''),
            citation=hit.get('citation', ''), url=hit.get('url'), freshness='realtime' if hit.get('kind') == 'tool_attraction' else 'historical')
            for hit in evidence_by_id.get(row.get('attraction_id'), []) if hit.get('citation')]
        point = row.get('location')
        if not point and row.get('longitude') is not None and row.get('latitude') is not None:
            point = [row['longitude'], row['latitude']]
        if not isinstance(point, (list, tuple)) or len(point) != 2:
            point = [None, None]
        area = planning_area(row, req['destination'])
        attractions.append(AttractionResearchItem(
            attraction_id=row_id,
            attraction_name=row['name'], description=row.get('description') or None,
            description_origin='verified_record' if row.get('citation_ids') else 'unknown',
            category=row.get('category'),
            is_main_candidate=main_attraction(row.get('category'), row.get('typecode'), row['name']),
            poi_id=str(row.get('poi_id') or '')[:100],
            indoor=row['indoor'] if row.get('indoor_known') else None,
            indoor_source='verified_record' if row.get('indoor_known') else 'unknown',
            location=LocationInfo(address=row.get('address', ''), longitude=point[0], latitude=point[1],
                **(dict(district=area.district, region=area.region, adcode=area.adcode,
                        business_area=area.business_area) if area else {}),
                coordinate_system=row.get('coordinate_system', 'GCJ02'),
                source_type='amap_mcp' if row.get('location_source') == 'amap_mcp' else 'pgvector' if point[0] is not None else 'unknown'),
            ticket_price=ticket_price(row)[0],
            ticket_price_status=ticket_price(row)[1],
            opening_hours=row.get('opening_hours') or None,
            opening_hours_status='verified_record' if row.get('opening_hours') else 'unknown',
            recommended_duration=row.get('duration_minutes'),
            recommended_duration_origin='model_estimate' if row.get('duration_source') == 'planning_suggestion' else 'unknown',
            suitable_for=[], popularity=None, popularity_status='unknown',
            recommendation_score=50, seasonal_suitability='unverified', source=references,
        ))
    try:
        requirements = {
            'destination': req['destination'], 'departure_city': req.get('origin') or None,
            'travel_date': req['departure'], 'travel_days': req['days'],
            'traveler_count': req['people'], 'total_budget': req['budget']*req['people'],
            'per_person_budget': req['budget'], 'interests': req.get('interests', []),
            'travel_style': req.get('pace', ''),
            'food_preference': req.get('food_preference', []),
            'dietary_constraints': req.get('dietary_constraints', []),
            'traveler_age_groups': [], 'physical_intensity': 'unknown',
            'special_requirements': list(dict.fromkeys([
                *([user_exclusion_text(state)] if user_exclusion_text(state) else []),
                *([req['travel_type']] if req.get('travel_type') else []),
                *(state.get('memory_context') or {}).get('long_term_preferences', {}).get('explicitly_saved', []),
            ]))[:20],
        }
        destination_info = DestinationResearchResult(
            destination=req['destination'], status='partial', attractions=attractions,
            unavailable_fields=[], data_notice='景点事实受当前 pgvector 景点证据约束。',
        )
        weather = state.get('weather', {})
        advice = DestinationWeather.analyze(weather, state['destination']['attractions'])
        unavailable = {stamp: list(ids) for stamp, ids in (state.get('event_constraints') or {}).get('unavailable_by_date', {}).items()}
        for item in advice.attraction_suitability:
            if item.suitability == 'avoid':
                unavailable.setdefault(item.date, []).append(item.attraction_id)
        existing_itinerary = None
        old_days = state.get('itinerary', {}).get('detailed_days', [])
        old_meta = state.get('itinerary', {}).get('planning_metadata', {})
        change = state.get('itinerary_change') or {}
        if old_days and int(old_meta.get('travel_days') or req['days']) == req['days']:
            try:
                typed_days = []
                for old_day in old_days:
                    activities = []
                    for item in old_day.get('activities', []):
                        copied = dict(item)
                        if copied.get('estimated_duration_source') == 'planning_suggestion':
                            copied['estimated_duration_source'] = 'model_estimate'
                        if isinstance(copied.get('transport_to_next'), dict):
                            copied['transport_to_next'] = {key: value for key, value in copied['transport_to_next'].items()
                                if key in TransportToNext.model_fields}
                        activities.append(copied)
                    typed_days.append({**old_day, 'activities': activities})
                existing_itinerary = ItineraryPlanResult.model_validate({
                    **old_meta, 'days': typed_days, 'destination': req['destination'],
                    'start_date': req['departure'], 'travel_days': req['days'],
                })
            except Exception:
                # 结构无效或来自旧版的快照不能锁定为不可变输入。
                existing_itinerary = None
        if change.get('add_attraction_names') and not change.get('replan_days'):
            change = {**change, 'replan_days': [1]}
        async def repair_progress(info):
            await runtime.emit('node_retry', {'node': 'itinerary', 'revision': state.get('revision', 0), **info})
        hotel = state.get('accommodation') or {}
        hotel_cost = (hotel.get('price_calculation') or {}).get('per_person_total_cny')
        if hotel_cost is None:
            hotel_cost = (hotel.get('per_person_night_cny') or 0)*max(0, req['days']-1)
        food_reserve = (cost_policy.get().unqueried_food_estimate(req)
                        if (state.get('agent_options') or {}).get('food_recommendations') is False else 0)
        other_cost = food_reserve + (state.get('transport', {}).get('daily_cny') or 0)*req['days']
        reserved = hotel_cost + other_cost
        recovered_hotel = None
        if reserved > req['budget']:
            recovered_hotel = affordable_accommodation(state, other_cost)
            if recovered_hotel:
                hotel = recovered_hotel
                reserved = hotel['price_calculation']['per_person_total_cny']+other_cost
        if reserved > req['budget']:
            raise AgentError('住宿、餐饮与交通预留已超过人均预算，请提高预算或调整住宿和出行方式。', code='budget_reservations')
        restored = getattr(runtime, 'itinerary_observations', {})
        observations = {(row['origin'], row['destination'], row.get('date')): row
                        for row in current_route_observations(state, restored)}
        measurements = dict(observations)
        queried = set()
        maps = AMapService(runtime.mcp) if isinstance(runtime.mcp, MCPGateway) else None

        async def verify_routes(plan, candidates):
            pending = {}
            for day in plan.days:
                if day.day in plan.preserved_days:
                    continue
                stops = [item for item in day.activities if item.attraction_id]
                for left, right in zip(stops, stops[1:]):
                    pair = (left.activity_name, right.activity_name)
                    key = (*pair, str(day.date))
                    prior = measurements.get(key) or measurements.get((*pair, None))
                    if prior and prior.get('minutes') is not None:
                        continue
                    if key in queried or len(queried) >= 12 or maps is None:
                        continue
                    places = []
                    for item in (left, right):
                        row = candidates[item.attraction_id]
                        point = [row.location.longitude, row.location.latitude]
                        if any(value is None for value in point):
                            break
                        places.append({'name': row.attraction_name, 'location': point})
                    if len(places) == 2:
                        pending.setdefault(str(day.date), []).append((key, places))
                        queried.add(key)
                    else:
                        measurements[key] = dict(origin=key[0], destination=key[1], date=str(day.date),
                            minutes=None, source='unknown', status='unavailable', reason='coordinates_missing')
            for stamp, pairs in pending.items():
                remaining = deadline_remaining()
                if remaining is not None and remaining <= 8:
                    for key, _ in pairs:
                        measurements[key] = dict(origin=key[0], destination=key[1], date=stamp,
                            minutes=None, source='unknown', status='not_queried', reason='budget_exhausted')
                    break
                try:
                    async with asyncio.timeout(min(19, remaining-5) if remaining is not None else 19):
                        rows = await maps.check_transit_pairs(req['destination'],
                            [places for _, places in pairs], travel_date=stamp)
                except (TimeoutError, ConnectionError):
                    rows = []
                returned = {(row['origin'], row['destination']) for row in rows}
                for key, _ in pairs:
                    if key[:2] not in returned:
                        measurements[key] = dict(origin=key[0], destination=key[1], date=stamp,
                            minutes=None, source='unknown', status='unavailable')
                for row in rows:
                    measurements[(row['origin'], row['destination'], stamp)] = {
                        **row, 'date': stamp, 'source': 'amap_mcp', 'status': 'available'}
                runtime.itinerary_observations = {'signature': route_request_signature(state),
                                                   'legs': list(measurements.values())[-100:]}
                await runtime.emit('route_observations', runtime.itinerary_observations)
            return list(measurements.values())[-100:]

        result = await ItineraryScheduler(runtime.model,
            max_replans=getattr(runtime, 'itinerary_max_replans', 5), on_progress=repair_progress,
            verify_routes=verify_routes).execute({
                'travel_requirements': requirements,
                'destination_info': destination_info,
                'user_input': '\n'.join(value for value in (req.get('notes', ''), change.get('instruction', '')) if value),
                'existing_itinerary': existing_itinerary,
                'replan_days': change.get('replan_days', []),
                'excluded_attraction_ids': change.get('excluded_attraction_ids', []),
                'add_attraction_names': change.get('add_attraction_names', []),
                'remove_attraction_names': change.get('remove_attraction_names', []),
                'weather_context': weather.get('days', {}),
                'weather_advice': advice.model_dump(mode='json'),
                'intercity_plan': journey,
                'review_feedback': (state.get('review') or {}).get('issues', []),
                'route_observations': list(observations.values())[-100:],
                'unavailable_by_date': unavailable,
                'transport_mode': state.get('transport', {}).get('mode', '市内交通（估算）'),
                'transfer_minutes': state.get('transport', {}).get('transfer_minutes', 30),
                'reserved_cost_per_person': reserved,
                'food_context': {
                    'dietary_constraints': req.get('dietary_constraints', [])},
            })
    except Exception as exc:
        if isinstance(exc, AgentError):
            raise
        if isinstance(exc, AgentExecutionError):
            prior = state.get('itinerary') or {}
            review = state.get('review') or {}
            constraints = state.get('event_constraints') or {}
            if (getattr(exc, 'code', None) == 'constraints_infeasible' and recovered_hotel
                    and reserved <= req['budget'] and review.get('passed')
                    and not state.get('itinerary_change')
                    and not constraints.get('unavailable_by_date') and not constraints.get('blocked_routes')
                    and len(prior.get('days', [])) == req['days']):
                return {'accommodation': hotel, 'itinerary': prior,
                    'degraded_fields': ['行程重排未完成，保留已审核行程并采用预算内住宿']}
            # 按智能体报告的实际尝试次数或已确认的输入约束记录原因，明确区分提前失败和达到重试上限。
            raise AgentError(str(exc), stage='itinerary', code=exc.code or 'itinerary_constraints',
                             retry_exhausted=exc.retry_exhausted) from exc
        raise AgentError('行程规划校验失败，未输出不合理安排',
                         code=getattr(exc, 'code', None) or 'itinerary_invalid') from exc

    legacy = ItineraryResult(days=[DaySchedule(
        day=day.day,
        title=' → '.join(activity.activity_name for activity in day.activities
                         if activity.activity_type == 'attraction' and not activity.is_optional)[:100] or '休息与自由安排',
        visits=[Visit(attraction_id=activity.attraction_id, time=activity.start_time,
                      duration=activity.estimated_duration, is_optional=activity.is_optional)
                for activity in day.activities if activity.activity_type == 'attraction'],
    ) for day in result.days])
    detailed_days = []
    used_verified_fallback = any(row.get('method') == 'verified_coverage'
        for row in result.repair_history)
    for day in result.days:
        if day.day in result.preserved_days:
            detailed_days.append(deepcopy(next(row for row in old_days if row['day'] == day.day)))
        else:
            detailed_days.append(day.model_dump(mode='json'))
    return {'itinerary_route_observations': {'signature': route_request_signature(state),
                'legs': list(measurements.values())[-100:]},
            **({'accommodation': recovered_hotel} if recovered_hotel else {}),
            **({'degraded_fields': ['行程模型未按时返回，已按已核验景点和约束程序编排行程']}
               if used_verified_fallback else {}),
            'itinerary': {**legacy.model_dump(mode='json'),
                          'detailed_days': detailed_days,
                          'planning_metadata': result.model_dump(mode='json') | {'days': []}}}
