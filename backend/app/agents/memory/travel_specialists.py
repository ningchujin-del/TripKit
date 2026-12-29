"""持久化审核通过的旅行子智能体证据，生命周期与所属运行一致。"""
from datetime import UTC, date, datetime, timedelta

from sqlalchemy import select

from app.agents.tools.hotel_tools import hotel_cache_key, valid_hotel_search
from app.agents.tools.travel_transport import rail_query_key
from app.models.agent_memory import TravelSpecialistMemory
from app.models.agent_run import AgentRun


SPECIALISTS = ('destination', 'itinerary', 'trip_services')


def load_specialists(db, user_id, conversation_id, city=None):
    if not conversation_id:
        return {}
    base = select(TravelSpecialistMemory.snapshot).join(AgentRun).where(AgentRun.user_id == user_id,
        AgentRun.thread_id == conversation_id, AgentRun.status == 'succeeded')
    if city:
        base = base.where(AgentRun.region == city)
    snapshots = {}
    for name in SPECIALISTS:
        row = db.scalar(base.where(TravelSpecialistMemory.specialist == name).order_by(AgentRun.id.desc()).limit(1))
        if row:
            snapshots[name] = row
    return snapshots


def save_specialists(db, run_id, state, policy):
    if not state.get('specialist_decisions'):
        return
    req = state['requirements']
    destination, itinerary, services = {}, {}, {}
    city = req['destination']
    refs = {row.get('citation'): row for row in state.get('knowledge', {}).get('sources', [])}
    destination['scenic_refs'] = [{
        'attraction_id': str(place['id']), 'citation': citation,
        'version': refs[citation].get('revision') or refs[citation].get('version'), 'source': refs[citation].get('kind'),
        'fetched_at': refs[citation].get('fetched_at'), 'queried_for': req['departure'],
        'indoor': place.get('indoor'), 'city': city,
    } for place in state.get('destination', {}).get('attractions', [])
        for citation in place.get('citation_ids', []) if citation in refs]
    captured = datetime.now(UTC).isoformat()
    destination['scenic_search'] = {'scope': req, 'captured_at': captured,
        'sources': [{**{key: val for key, val in row.items() if key in ('citation', 'source_id', 'chunk_id',
            'chunk', 'title', 'kind', 'region', 'revision', 'channel', 'embedding_profile', 'facts', 'content_hash',
            'attraction_id', 'url', 'filename')}, 'memory_observed_at': row.get('memory_observed_at', captured)}
            for row in refs.values() if row.get('kind') == 'attraction']}
    weather = state.get('weather') or {}
    if weather.get('status') in ('available', 'partial') and weather.get('fetched_at'):
        destination['weather'] = {'scope': [city, req['departure'], req['days']], 'snapshot': weather,
                                  'analysis': state.get('weather_analysis', {})}
    events = state.get('event_monitor') or {}
    if events.get('status') in ('available', 'partial'):
        destination['notices'] = {'scope': [city, req['departure'], req['days']], 'snapshot': events}

    locked = (state.get('itinerary') or {}).get('planning_metadata', {}).get('preserved_days', [])
    first = date.fromisoformat(req['departure'])
    itinerary['schedule'] = {'scope': req, 'days': (state.get('itinerary') or {}).get('detailed_days', []),
        'locked_dates': [(first+timedelta(days=day-1)).isoformat() for day in locked]}
    routes = state.get('transport_plan') or {}
    itinerary['routes'] = {'city': city, 'snapshot': {**routes, 'legs': [leg for leg in routes.get('legs', [])
        if leg.get('duration_source') in ('amap_mcp', 'rail_mcp') and leg.get('fetched_at')]}}
    rail = state.get('rail_plan') or {}
    if rail.get('options') and rail.get('source') == 'rail_12306':
        itinerary['rail'] = {'scope': list(rail_query_key(req)), 'plan': rail}

    hotel = state.get('accommodation') or {}
    for report in hotel.get('mcp_sources', {}).values():
        if valid_hotel_search(report, req, policy.hotel_quote_ttl_seconds):
            fields = ('status', 'service', 'source', 'fetched_at', 'notice', 'hotels')
            services['hotel_search'] = {'scope': list(hotel_cache_key(req)),
                'report': {key: report[key] for key in fields if key in report}}
            break
    food = state.get('food') or {}
    meals = [meal for meal in food.get('daily_meals', []) if meal.get('query_status') == 'available'
             and meal.get('fetched_at')]
    if meals:
        services['food'] = {'city': city, 'snapshot': {
            **{key: food[key] for key in ('ranking_preferences', 'cuisine_preferences', 'dietary_constraints') if key in food},
            'daily_meals': meals}}
    services['ledger'] = state.get('budget_plan', {})
    for name, snapshot in zip(SPECIALISTS, (destination, itinerary, services), strict=True):
        db.add(TravelSpecialistMemory(run_id=run_id, specialist=name, snapshot=snapshot))
