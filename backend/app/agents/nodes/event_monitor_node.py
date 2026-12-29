from app.agents.services.travel_risks import TravelRiskCheck
from app.agents.tools.travel_event_tools import TravelEventTools
from app.agents.services.destination_weather import DestinationWeather
from app.agents.services.travel_risks import itinerary_slots
from app.agents.schemas.travel_events import EventImpact


def constraints_for_monitor(state, monitor):
    constraints = state.get('event_constraints') or {}
    unavailable = {stamp: list(ids) for stamp, ids in constraints.get('unavailable_by_date', {}).items()}
    blocked_routes = list(constraints.get('blocked_routes', []))
    dates = {day['day']: day['date'] for day in state.get('itinerary', {}).get('detailed_days', [])}
    events = {event['event_id']: event for event in monitor.get('events', [])}
    for impact in monitor.get('impacts', []):
        if not impact['requires_replan']:
            continue
        stamp = dates.get(impact['day'])
        if stamp:
            ids = impact.get('attraction_ids', [])
            if events.get(impact['event_id'], {}).get('whole_region'):
                ids = [str(row['id']) for row in state.get('destination', {}).get('attractions', [])]
            unavailable[stamp] = sorted(set(unavailable.get(stamp, [])) | set(ids))
        if impact.get('route'):
            segment = {**impact['route'], 'day': impact['day'], 'date': stamp}
            if segment not in blocked_routes:
                blocked_routes.append(segment)
    return {'unavailable_by_date': unavailable, 'blocked_routes': blocked_routes}


async def event_monitor(state, runtime):
    tool = getattr(runtime, 'event_tool', None) or TravelEventTools()
    result = await TravelRiskCheck(tool).execute(state)
    analysis = DestinationWeather.analyze(state.get('weather') or {}, state.get('destination', {}).get('attractions', []))
    avoid = {(item.date, item.attraction_id) for item in analysis.attraction_suitability if item.suitability == 'avoid'}
    for slot in itinerary_slots(state):
        stamp = slot['start'].date().isoformat()
        if (stamp, slot['id']) in avoid:
            result.impacts.append(EventImpact(event_id=f'forecast-risk:{stamp}', kind='weather_risk',
                day=slot['day'], attraction_ids=[slot['id']], requires_replan=True,
                reason='日期预报存在严重风险，且该活动室外属性已核实；这不是官方预警公告。'))
    result.affected_days = sorted({item.day for item in result.impacts if item.requires_replan})
    result.needs_replan = bool(result.affected_days)
    if avoid and result.needs_replan:
        result.retry_agents = sorted(set(result.retry_agents) | {'itinerary', 'route_optimizer'})
    history = list(state.get('event_history', []))
    history.append(result.model_dump(mode='json'))
    return {'event_monitor': result.model_dump(mode='json'), 'event_history': history[-10:],
            'weather_analysis': analysis.model_dump(mode='json')}
