"""根据最终路线中每餐的位置安排餐饮查询。"""
import asyncio
from datetime import UTC, date, datetime, timedelta
from time import monotonic

from app.agents.skills.location_normalizer import LocationNormalizer
from app.agents.services.travel_windows import intercity_plan, local_window, travelling_meal
from app.agents.tools.dining_mcp import DiningSearch
from app.agents.memory.conversation_memory import task_memory
from app.agents.services.observations import evidence_is_current
from app.agents.services.model_adapter import deadline_remaining
from app.core.agent_policy import FoodPolicy, cost_policy


MEALS = {'早餐': 'breakfast', '午餐': 'lunch', '晚餐': 'dinner'}
REASONS = {
    'disabled': '本次未启用附近餐厅查询。',
    'not_scheduled': '当前日程未安排该餐次。',
    'in_transit': '该餐次位于城际出行时段，地点待确认。',
    'no_anchor': '该餐次附近没有可用于查询的路线地点。',
    'no_result': '附近查询未返回可确认的餐厅。',
    'timeout': '附近餐厅查询超时，尚未取得结果。',
    'unavailable': '餐饮服务暂不可用，餐厅与价格待核实。',
    'budget': '本次查询预算已用尽，该餐次尚未覆盖。',
}


def _meal_type(activity, previous, day):
    title = activity.get('activity_name', '')
    return MEALS.get(title.split('/')[0]) or next(
        (meal['meal_type'] for meal in previous if meal['day'] == day
         and meal.get('restaurant_name') and meal['restaurant_name'] == title), None)


def _anchors(row, normalizer):
    point = row.get('location')
    if isinstance(point, dict):
        point = (point.get('longitude'), point.get('latitude'))
    if not isinstance(point, (list, tuple)) or len(point) != 2:
        point = (row.get('longitude'), row.get('latitude'))
    return tuple(value for value in normalizer.candidates(
        longitude=point[0], latitude=point[1], address=row.get('address') or '',
        area=row.get('area') or '', name=row.get('name') or '')
        if value != normalizer.city)


def _minute(time):
    try:
        hour, minute = map(int, time.split(':')[:2])
        return hour*60+minute
    except (AttributeError, ValueError):
        return None


def _meal_scopes(state):
    req = state['requirements']
    previous = (state.get('food') or {}).get('daily_meals', [])
    itinerary = state.get('itinerary') or {}
    by_day = {row['day']: row['activities'] for row in itinerary.get('detailed_days', [])}
    legacy = {row['day']: row['visits'] for row in itinerary.get('days', [])}
    attractions = {str(row['id']): row for row in (state.get('destination') or {}).get('attractions', [])}
    normalizer = LocationNormalizer(req['destination'])
    journey = (state.get('transport') or {}).get('intercity_plan') or intercity_plan(req)
    departure = date.fromisoformat(req['departure'])
    fallback_times = {'breakfast': 8*60, 'lunch': 12*60, 'dinner': 18*60}
    for day in range(1, req['days']+1):
        activities = by_day.get(day, [])
        visits = [row for row in activities if row.get('activity_type') == 'attraction'
                  and not row.get('is_optional')] or legacy.get(day, [])
        visits = [(row, attractions.get(str(row.get('attraction_id')))) for row in visits]
        meal_activities = {_meal_type(row, previous, day): row for row in activities
                           if row.get('activity_type') == 'meal'}
        for meal, default_time in fallback_times.items():
            activity = meal_activities.get(meal)
            scope = {'day': day, 'date': (departure+timedelta(days=day-1)).isoformat(),
                     'meal_type': meal, 'time': activity.get('start_time') if activity else None}
            when = _minute(scope['time'])
            if journey.get('required') and when is not None:
                start, end = local_window(journey, day, req['days'])
                meal_end = _minute(activity.get('end_time'))
                in_transit = not start <= when < end or meal_end is not None and meal_end > end
            else:
                in_transit = travelling_meal(journey, day, req['days'], meal)
            if in_transit:
                yield scope, (), 'in_transit'
                continue
            if day in by_day and not activity:
                yield scope, (), 'not_scheduled'
                continue
            ranked = []
            for visit, row in visits:
                if row is None:
                    continue
                start = _minute(visit.get('start_time') or visit.get('time'))
                if start is None:
                    continue
                end = _minute(visit.get('end_time'))
                if end is None:
                    end = start + (visit.get('duration') or 0)
                at = when if when is not None else default_time
                ranked.append((max(start-at, at-end, 0), start, row))
            anchors = next((points for _, _, row in sorted(ranked, key=lambda item: item[:2])
                            if (points := _anchors(row, normalizer))), ())
            yield scope, anchors, None if anchors else 'no_anchor'


def _result(state, meals, *, estimate=None):
    req = state['requirements']
    restaurants = {row['restaurant_id']: row for meal in meals for row in meal.get('candidates', [])
                   if meal.get('restaurant_id') == row['restaurant_id']}
    covered = sum(meal['query_status'] == 'available' for meal in meals)
    missing = sum(meal['reason_code'] in {'no_anchor', 'no_result', 'timeout', 'unavailable', 'budget'}
                  for meal in meals)
    if estimate is not None:
        notice = '本次未查询附近餐厅，餐费由规划策略估算。'
    elif covered:
        notice = f'{covered} 个餐次取得附近餐厅参考，{missing} 个餐次待确认。请向商家核实营业情况、菜品和忌口。'
    else:
        notice = '当前没有可用的附近餐厅参考。各日期的具体原因见餐次记录。'
    return {'food': {
        'status': 'partial' if covered and missing else 'available' if covered else 'unavailable',
        'restaurants': list(restaurants.values()), 'daily_meals': meals,
        'cuisine_preferences': req.get('food_preference', []),
        'dietary_constraints': req.get('dietary_constraints', []),
        'estimated_cost_per_person': estimate, 'cost_source': 'budget_estimate' if estimate is not None else 'unknown',
        'data_notice': notice,
    }, **({'degraded_fields': ['部分行程餐次缺少餐厅查询结果' if covered else '美食数据暂缺']} if missing else {})}


def _uncovered(scope, reason, *, source='unknown', attempts=()):
    return {**scope, 'query_status': 'not_queried' if reason in (
        'disabled', 'not_scheduled', 'in_transit', 'no_anchor', 'budget') else 'unknown',
        'reason_code': reason, 'recommended_reason': REASONS[reason],
        'notes': [REASONS[reason]], 'estimated_cost_per_person': None, 'cost_source': 'unknown',
        'source': source, 'attempts': list(attempts)}


def unavailable_food(state, reason, *, estimate=None):
    meals = [_uncovered(scope, cause or reason, source='dining.nearby' if not cause and reason == 'timeout' else 'unknown')
             for scope, _, cause in _meal_scopes(state)]
    return _result(state, meals, estimate=estimate)


def _fresh(meal, policy, now):
    return evidence_is_current(meal.get('fetched_at'), policy.evidence_ttl_seconds, now=now)


def _rank(rows, preferred, used, dietary=()):
    avoid = [term.removeprefix('忌').removeprefix('不吃').removesuffix('过敏')
             for term in dietary if term.startswith(('忌', '不吃')) or term.endswith('过敏')]
    required = [term for term in dietary if term in ('素食', '纯素', '清真')]

    def rank(row):
        text = row['restaurant_name'] + ' ' + row['food_type']
        distance = row.get('distance_m')
        return (sum(term in text for term in avoid if term),
                -sum(term in text for term in required), row['restaurant_id'] in used,
                -sum(term in text for term in preferred if term),
                distance if distance is not None else float('inf'),
                row.get('average_cost_source') != 'verified_record',
                -(row.get('rating') or 0), row['restaurant_id'])
    return sorted(rows, key=rank)


async def food(state, runtime, *, lookup_pass=None):
    started = monotonic()
    req = state['requirements']
    if (state.get('agent_options') or {}).get('food_recommendations') is False:
        estimate = cost_policy.get().unqueried_food_estimate(req)
        return unavailable_food(state, 'disabled', estimate=estimate)
    policy = getattr(runtime, 'food_policy', None) or FoodPolicy()
    search = getattr(runtime, 'dining', None)
    if search is None and getattr(runtime, 'mcp', None) is not None:
        search = DiningSearch(runtime.mcp, policy)
    if search is None:
        return unavailable_food(state, 'unavailable')

    slots = list(_meal_scopes(state))
    previous_food = state.get('food') or {}
    previous = {(row['date'], row['meal_type']): row for row in previous_food.get('daily_meals', [])
                if row.get('date') and row.get('meal_type')}
    now = datetime.now(UTC)
    reusable, results, tasks = {}, {}, {}
    attempted = set()
    progress = state.get('dining_progress', {}) if lookup_pass == 'fallback' else {}
    limit = max(0, policy.max_lookups - progress.get('lookups', 0))
    fallback = set()
    for scope, anchors, reason in slots:
        key = (scope['date'], scope['meal_type'])
        prior = previous.get(key, {})
        if (not reason and prior.get('scope') == {**scope, 'anchors': list(anchors), 'radius_m': policy.search_radius_m}
                and prior.get('candidates') and _fresh(prior, policy, now)):
            reusable[key] = prior
    semaphore = asyncio.Semaphore(policy.concurrency)

    async def lookup(anchors):
        async with semaphore:
            attempted.add(anchors)
            try:
                selected = anchors[:1] if lookup_pass == 'primary' else anchors[1:2] if lookup_pass == 'fallback' else anchors
                results[anchors] = await search.search(req['destination'], selected)
            except (TimeoutError, OSError):
                results[anchors] = ([], ['timeout'])

    # 先给每个日期分配查询机会，再安排其他独立地标的查询。
    prioritized = sorted(slots, key=lambda slot: (slot[0]['meal_type'] != 'lunch',
                       slot[0]['meal_type'] != 'dinner', slot[0]['day']))
    try:
        for scope, anchors, reason in prioritized:
            key = (scope['date'], scope['meal_type'])
            prior = previous.get(key, {})
            can_fallback = (len(anchors) > 1 and policy.max_location_attempts > 1 and
                            prior.get('reason_code') in ('no_result', 'unavailable', 'timeout'))
            if (not reason and key not in reusable and anchors not in tasks and len(tasks) < limit
                    and (lookup_pass != 'fallback' or can_fallback)):
                tasks[anchors] = asyncio.create_task(lookup(anchors))
        if tasks:
            remaining = deadline_remaining()
            timeout = max(0, policy.search_timeout-progress.get('seconds', 0))
            if remaining is not None:
                timeout = min(timeout, max(0, remaining-.25))
            await asyncio.wait(tasks.values(), timeout=timeout)
    finally:
        for task in tasks.values():
            if not task.done():
                task.cancel()
        await asyncio.gather(*tasks.values(), return_exceptions=True)

    meals, used = [], set()
    preferences = req.get('food_preference') or task_memory(state, 'food').get(
        'saved_preferences', {}).get('dietary_preferences', [])
    for scope, anchors, reason in slots:
        key = (scope['date'], scope['meal_type'])
        prior = reusable.get(key)
        if reason:
            meals.append(_uncovered(scope, reason))
            continue
        if prior:
            rows, attempts = prior['candidates'], prior.get('attempts', [])
        elif anchors in tasks:
            if anchors not in attempted:
                meals.append(_uncovered(scope, 'budget'))
                continue
            rows, attempts = results.get(anchors, ([], ['timeout']))
            if lookup_pass == 'fallback':
                attempts = [*previous.get(key, {}).get('attempts', []), *attempts]
        else:
            if lookup_pass == 'fallback' and key in previous:
                meals.append(previous[key])
                continue
            meals.append(_uncovered(scope, 'budget'))
            continue
        if not rows:
            if lookup_pass == 'primary' and policy.max_location_attempts > 1 and len(anchors) > 1:
                fallback.add(anchors)
            reason = 'timeout' if 'timeout' in attempts else 'no_result' if 'no_result' in attempts else 'unavailable'
            meals.append(_uncovered(scope, reason, source=search.capability, attempts=attempts))
            continue
        if (prior and preferences == previous_food.get('ranking_preferences', previous_food.get('cuisine_preferences', []))
                and req.get('dietary_constraints', []) == previous_food.get('dietary_constraints', [])):
            candidates = rows[:policy.max_candidates]
        else:
            candidates = _rank(rows, preferences, used, req.get('dietary_constraints', []))[:policy.max_candidates]
        candidate = candidates[0]
        used.add(candidate['restaurant_id'])
        notice = '附近地图餐厅参考，未核实该餐次营业、忌口或实际消费。'
        meals.append({**candidate, **scope, 'query_status': 'available', 'reason_code': None,
                      'cost_source': candidate['average_cost_source'],
                      'estimated_cost_per_person': candidate['average_cost'],
                      'recommended_reason': notice, 'notes': [notice], 'attempts': attempts,
                      'scope': {**scope, 'anchors': list(anchors), 'radius_m': policy.search_radius_m},
                      'candidates': candidates, 'reused': prior is not None})
    result = _result(state, meals)
    result['food']['ranking_preferences'] = preferences
    if lookup_pass:
        seconds = progress.get('seconds', 0) + monotonic()-started
        lookups = progress.get('lookups', 0) + len(attempted)
        result['dining_progress'] = {'lookups': lookups, 'seconds': seconds,
            'fallback_needed': bool(fallback and lookups < policy.max_lookups and seconds < policy.search_timeout)}
    return result
