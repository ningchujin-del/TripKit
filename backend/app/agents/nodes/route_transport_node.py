"""在优化行程顺序后查询详细交通路线。"""
from datetime import date, timedelta
from app.agents.contract import AgentExecutionError
from app.agents.services.route_query import RouteQuery
from app.agents.provider import AgentError
from app.agents.tools.transport_tools import ProjectTransportTools
from app.agents.schemas.transport import TransportPlanResult
from app.agents.services.itinerary_rules import route_request_signature, transit_minutes
from app.agents.services.reflection import fingerprint
from app.agents.services.observations import evidence_is_current, record_tool
from app.core.agent_policy import cost_policy, execution_policy


async def route_transport(state, runtime, *, estimates_only=False):
    detailed = state.get('itinerary', {}).get('detailed_days', [])
    if not detailed:
        return {'transport_plan': {'legs': [], 'data_notice': '没有分时行程，未查询路线。'}}
    requirements = state['requirements']
    signature = route_request_signature(state)
    scenic_locations = {}
    for row in state.get('destination', {}).get('attractions', []):
        point = row.get('location')
        if (not point and row.get('coordinate_system') in (None, 'GCJ02', 'GCJ-02')
                and row.get('longitude') is not None and row.get('latitude') is not None):
            point = [row['longitude'], row['latitude']]
        record = {'location': point, 'address': row.get('address', ''), 'city': requirements['destination']}
        for key in ('id', 'attraction_id'):
            if row.get(key) is not None:
                scenic_locations[str(row[key])] = record
    try:
        scoped = {}
        blocked = (state.get('event_constraints') or {}).get('blocked_routes', [])
        for left, right in RouteQuery._ordered_legs(detailed, scenic_locations):
            pair = left['day'], left['name'], right['name']
            scoped[pair] = fingerprint({
                'left': left, 'right': right, 'preference': requirements.get('transport_preference', ''),
                'people': requirements['people'], 'rates': cost_policy.get().model_dump(),
                'blocked': [row for row in blocked if row.get('origin') == left['name']
                            and row.get('destination') == right['name'] and row.get('day') in (None, left['day'])
                            and row.get('date') in (None, left.get('date'))],
            })
        requested = list(scoped)
        existing = state.get('transport_plan') or {}
        try:
            prior = TransportPlanResult.model_validate(existing)
        except ValueError:
            prior = TransportPlanResult()
        ttl = execution_policy.get().route_quote_ttl_seconds
        reusable = {}
        live_scopes = getattr(runtime, 'route_query_scopes', set())
        for leg in prior.legs:
            pair = leg.day, leg.origin, leg.destination
            if pair not in scoped or leg.scope_signature != scoped[pair]:
                continue
            verified = leg.duration_source in ('amap_mcp', 'rail_mcp')
            if (verified and leg.duration is not None and evidence_is_current(leg.fetched_at, ttl)
                    or not verified and leg.scope_signature in live_scopes):
                reusable[pair] = leg
        plan = prior if requested and len(prior.legs) == len(requested) and list(reusable) == requested else None
        if reusable:
            record_tool('transport.route_snapshot', 'available', source='checkpoint',
                        references=[leg.scope_signature for leg in reusable.values()])
        if plan is None:
            reusable_days = {day['day'] for day in detailed
                if all(pair in reusable for pair in requested if pair[0] == day['day'])}
            cached = [reusable[pair] for pair in requested if pair in reusable]
            plan = await RouteQuery(runtime.model,
                ProjectTransportTools(None if estimates_only else runtime.mcp, requirements.get('transport_preference') or '')).execute({
                    'travel_requirements': {
                        'destination': requirements['destination'],
                        'departure_city': requirements.get('origin') or None,
                        'travel_date': requirements['departure'], 'travel_days': requirements['days'],
                        'traveler_count': requirements['people'],
                        'total_budget': requirements['budget']*requirements['people'],
                        'per_person_budget': requirements['budget'],
                        'transport_preference': requirements.get('transport_preference') or '',
                        'travel_style': requirements.get('pace') or '',
                    },
                    'itinerary_days': [day for day in detailed if day['day'] not in reusable_days],
                    'scenic_locations': scenic_locations,
                    'blocked_routes': blocked,
                    'reused_legs': list(reusable),
                    'default_transfer_minutes': state.get('transport', {}).get('transfer_minutes', 30),
                })
            if cached:
                by_pair = {(leg.day, leg.origin, leg.destination): leg for leg in [*cached, *plan.legs]}
                plan.legs = [by_pair[pair] for pair in requested if pair in by_pair]
                distances = [leg.distance for leg in plan.legs if leg.distance is not None]
                durations = [leg.duration for leg in plan.legs if leg.duration is not None]
                costs = [leg.estimated_cost for leg in plan.legs if leg.estimated_cost is not None]
                plan.total_distance = round(sum(distances), 2) if distances else None
                plan.total_duration = sum(durations) if durations else None
                plan.total_estimated_cost = round(sum(costs), 2) if costs else None
                plan.preferred_mode = ' / '.join(dict.fromkeys(leg.transport_mode for leg in plan.legs))
    except AgentExecutionError as exc:
        raise AgentError(str(exc), code=exc.code, retry_exhausted=exc.retry_exhausted) from exc
    except Exception as exc:
        raise AgentError('景点间交通查询或处理失败，未完成路段保持待核实。',
                         code=getattr(exc, 'code', None) or 'transport_query_failed') from exc

    plan.request_signature = signature
    legs = plan.legs
    for leg in legs:
        leg.scope_signature = scoped.get((leg.day, leg.origin, leg.destination), '')
    live_scopes.update(leg.scope_signature for leg in legs if leg.scope_signature)
    leg_by_pair = {(leg.day, leg.origin, leg.destination): leg for leg in legs}
    enriched_days = []
    for day in detailed:
        if day['day'] in state['itinerary'].get('planning_metadata', {}).get('preserved_days', []):
            enriched_days.append(day)
            continue
        activities = [dict(item) for item in day.get('activities', [])]
        attractions = [item for item in activities if item.get('activity_type') == 'attraction']
        for left, right in zip(attractions, attractions[1:]):
            leg = leg_by_pair.get((day['day'], left.get('activity_name', ''), right.get('activity_name', '')))
            if leg:
                left['transport_to_next'] = {
                    'mode': leg.transport_mode, 'estimated_minutes': leg.duration,
                    'source': 'verified_tool' if leg.source in ('amap_mcp', 'rail_mcp') else
                              'planning_estimate' if leg.source == 'planning_estimate' else 'unknown',
                    'distance_km': leg.distance, 'estimated_cost_cny': leg.estimated_cost,
                    'distance_source': leg.distance_source, 'duration_source': leg.duration_source,
                    'cost_source': leg.cost_source,
                    'route_description': leg.route_description,
                }
        enriched_days.append({**day, 'activities': activities})
    itinerary = dict(state['itinerary'])
    itinerary['detailed_days'] = enriched_days
    transport_plan = plan.model_dump(mode='json')
    prior = state.get('itinerary_route_observations') or {}
    observations = {(row['origin'], row['destination'], row.get('date')): row for row in prior.get('legs', [])
                    if prior.get('signature') == signature}
    for leg in transport_plan['legs']:
        stamp = ((date.fromisoformat(requirements['departure'])+timedelta(days=leg['day']-1)).isoformat()
                 if leg.get('day') is not None else None)
        key = (leg['origin'], leg['destination'], stamp)
        minutes = transit_minutes(leg, verified_only=True)
        previous = observations.get(key) or observations.get((*key[:2], None))
        if minutes is not None:
            observations[key] = dict(origin=key[0], destination=key[1], date=stamp,
                minutes=minutes, source='amap_mcp', status='available', fetched_at=leg.get('fetched_at'))
        elif not previous or previous.get('minutes') is None:
            observations[key] = dict(origin=key[0], destination=key[1], date=stamp,
                minutes=None, source='unknown', status='unavailable')
    return {'transport_plan': transport_plan, 'itinerary': itinerary,
            'itinerary_route_observations': {'signature': signature, 'legs': list(observations.values())[-100:]}}
