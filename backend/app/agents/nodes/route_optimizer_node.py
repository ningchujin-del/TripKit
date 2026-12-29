"""在时间窗约束下进行多目标路线优化，并保留方案对比。"""
from itertools import islice, permutations
from functools import cache
from app.core.agent_policy import route_policy
from app.agents.services.itinerary_rules import opening_windows
from app.agents.services.ticket_evidence import ticket_price
from app.agents.schemas.route_optimizer import OptimizationPreference, RouteObjectiveChoice
from app.agents.provider import AgentError
from app.agents.services.itinerary_rules import current_route_observations, transit_minutes
from app.agents.tools.transport_tools import _haversine

from app.agents.state import RouteOptimizationResult


async def route_optimizer(state, runtime):
    from app.agents.services.route_optimization import RouteOptimization
    result = await RouteOptimization(runtime.model).execute(state)
    return result


async def _optimize_route_state(state, model):
    """根据实测路线、几何距离和时间窗调整每日游览顺序。

    模型只选择目标权重，顺序和指标由确定性算法计算。找不到更好的可行顺序时，保留输入顺序并说明原因。
    """
    itinerary = state['itinerary']
    detailed = itinerary.get('detailed_days', [])
    if not detailed:
        detailed = _legacy_detailed_days(itinerary, state)
    if not detailed:
        return {'route_optimization': {
            'days': itinerary.get('days', []),
            'strategy': '没有景点行程，未执行路线优化。', 'source_status': 'unchanged',
            'comparison': {}, 'optimization_reasons': ['Itinerary Agent 未提供可优化的景点活动。'],
            'infeasible_days': [],
        }, 'itinerary': itinerary}
    preferences = await _optimization_preferences(state, model)
    attractions = {str(row.get('id') or row.get('attraction_id')): row
                   for row in state.get('destination', {}).get('attractions', [])}
    ids_by_name = {row['name']: ident for ident, row in attractions.items()}
    observations = current_route_observations(state)
    matrix = {}
    source = 'unknown'
    optimized_days, comparisons, infeasible, reasons = [], [], [], []
    for original_day in detailed:
        day = dict(original_day)
        transport_plan = state.get('transport_plan') or {}
        matrix = _coordinates_and_matrix(attractions, {**transport_plan, 'legs': [
            leg for leg in transport_plan.get('legs', []) if leg.get('day') in (None, day['day'])]},
            state.get('transport', {}))
        for row in observations:
            if row.get('date') not in (None, day.get('date')) or row.get('minutes') is None:
                continue
            edge = matrix.get((ids_by_name.get(row['origin']), ids_by_name.get(row['destination'])))
            if edge:
                edge.update(public_minutes=row['minutes'], public_verified=True)
                if edge['time_source'] != 'amap_mcp':
                    edge.update(duration_minutes=row['minutes'], time_source='amap_mcp')
        source = _source_label({value.get('distance_source') for value in matrix.values()})
        activities = [dict(item) for item in day.get('activities', [])]
        original_order = [str(row['attraction_id']) for row in sorted(activities, key=_start)
                          if row.get('activity_type') == 'attraction' and row.get('attraction_id')]
        preserved = itinerary.get('planning_metadata', {}).get('preserved_days', [])
        if state.get('itinerary_change') and day.get('day') in preserved:
            optimized_days.append(day)
            comparisons.append(_comparison(day, original_order, original_order, matrix, source,
                                            True, '用户仅调整其他日期，保留本日已审核安排。'))
            continue
        if len(original_order) < 2:
            optimized_days.append(day)
            comparisons.append(_comparison(day, original_order, original_order, matrix, source,
                                            True, '景点少于两个，无需重排。'))
            continue
        preference = preferences.model_dump(mode='json')
        def can_transfer(left, right):
            edge = _edge(left, right, matrix)
            return not edge.get('public_verified') or edge['public_minutes'] <= route_policy.get().max_transit_minutes

        @cache
        def route_cost(left, right):
            if not can_transfer(left, right):
                return float('inf')
            return _weighted_edge(left, right, matrix, preference, attractions, state.get('requirements', {}))
        if len(original_order) <= route_policy.get().exact_optimization_stop_limit:
            proposed = held_karp_order(original_order, route_cost)
            algorithm = 'Held-Karp TSP'
        else:
            proposed = greedy_time_window_order(original_order, route_cost, attractions, activities)
            proposed = two_opt(proposed, route_cost)
            algorithm = '贪心 + 2-opt'

        feasible_day, feasible, reason = _reschedule_day(
            day, proposed, attractions, matrix, state.get('transport', {}),
            state.get('requirements', {}))
        if not feasible:
            # 距离更短的旅行商方案也须满足时间窗和单日时长约束。
            # 不可行时先尝试贪心顺序。
            fallback_order = greedy_time_window_order(original_order, route_cost, attractions, activities)
            feasible_day, feasible, fallback_reason = _reschedule_day(
                day, fallback_order, attractions, matrix, state.get('transport', {}),
                state.get('requirements', {}))
            if feasible:
                proposed, algorithm, reason = fallback_order, '带时间窗贪心', '原 TSP 顺序不可行；采用满足时间窗的贪心顺序。'
            else:
                for order in islice(permutations(original_order), route_policy.get().max_reordering_attempts):
                    if any(not can_transfer(left, right) for left, right in zip(order, order[1:])):
                        continue
                    feasible_day, feasible, _ = _reschedule_day(day, order, attractions, matrix,
                        state.get('transport', {}), state.get('requirements', {}))
                    if feasible:
                        proposed, algorithm = list(order), '带约束的顺序校验'
                        break
                if not feasible:
                    proposed, feasible_day = original_order, day
                    reason = f'{reason}；备选顺序也不可行：{fallback_reason}。'
                    infeasible.append({'day': day['day'], 'reason': reason})
        if feasible and _sequence_cost(proposed, route_cost) >= _sequence_cost(original_order, route_cost)-1e-6:
            fallback_day, original_feasible, original_reason = _reschedule_day(day, original_order, attractions, matrix,
                state.get('transport', {}), state.get('requirements', {}))
            if original_feasible:
                proposed, feasible_day = original_order, fallback_day
                reason = '多目标成本未改善，保留用户原有访问顺序。'
            else:
                reason = f'原顺序未通过校验（{original_reason}），采用满足约束的备选顺序。'
        elif feasible:
            reason = f'{algorithm} 降低了多目标路线成本，并保留景点时间窗。'
        optimized_days.append(feasible_day)
        comparisons.append(_comparison(day, original_order, proposed, matrix, source, feasible, reason))
        if original_order != proposed:
            reasons.append(f"第{day['day']}天：{reason}")

    detailed_out = optimized_days
    legacy_days = []
    for day in detailed_out:
        visits = [{'attraction_id': row['attraction_id'], 'time': row['start_time'],
                   'duration': row['estimated_duration'], 'is_optional': row.get('is_optional', False)}
                  for row in sorted(day.get('activities', []), key=_start)
                  if row.get('activity_type') == 'attraction' and row.get('attraction_id')]
        original = next((row for row in itinerary.get('days', []) if row.get('day') == day.get('day')), {})
        legacy_days.append({**original, 'day': day['day'],
            'title': ' → '.join(attraction.get('name', visit['attraction_id']) for visit in visits
                if not visit['is_optional'] and (attraction := attractions.get(str(visit['attraction_id']))))[:100] or '休息与自由安排',
            'visits': visits})
    source = _source_label({row['distance_source'] for row in comparisons})
    comparison = {
        'days': comparisons,
        'total_distance_before_km': _sum_metric(comparisons, 'before_distance_km'),
        'total_distance_after_km': _sum_metric(comparisons, 'after_distance_km'),
        'total_travel_minutes_before': _sum_metric(comparisons, 'before_travel_minutes'),
        'total_travel_minutes_after': _sum_metric(comparisons, 'after_travel_minutes'),
        'distance_source': source,
        'time_source': _source_label({row['time_source'] for row in comparisons}),
    }
    result = RouteOptimizationResult(
        days=[{'day': row['day'], 'title': row['title'],
               'visits': row['visits']} for row in legacy_days],
        strategy='Dijkstra 路段成本 + '+('Held-Karp TSP（每日不超过9个景点）' if all(len(c['before_attraction_ids']) <= 9 for c in comparisons) else '贪心 + 2-opt')
                 +' + 时间窗可行性调度 + 舒适度/兴趣多目标评分。',
        source_status=source if source in ('amap_mcp', 'mixed', 'planning_estimate') else 'area_grouping' if matrix else 'unchanged',
        comparison=comparison, optimization_reasons=reasons,
        infeasible_days=infeasible,
    ).model_dump(mode='json')
    itinerary.update(days=legacy_days, detailed_days=detailed_out)
    return {'itinerary': itinerary, 'route_optimization': result}


async def _optimization_preferences(state, model):
    req = state.get('requirements', {})
    text = ' '.join(str(req.get(key) or '') for key in ('notes', 'transport_preference')).casefold()
    groups = (
        ('budget', ('省钱', '经济', '预算', '便宜'), '预算'),
        ('time', ('省时', '快速', '效率', '赶时间'), '时间'),
        ('comfort', ('舒适', '轻松', '少走', '慢游'), '舒适度'),
    )
    choices = {objective: label for objective, words, label in groups if any(word in text for word in words)}
    ambiguous = bool(choices and any(word in text for word in ('不用', '不必', '不要', '不想', '不能')))
    if len(choices) == 1 and not ambiguous:
        objective, label = next(iter(choices.items()))
    elif choices and model:
        try:
            raw = await model.structured('RouteObjective',
                '根据本轮明确交通要求在允许的目标中选择一个。若要求含糊或明确拒绝这些偏好，选择 balanced。',
                {'travel_request': text, 'allowed_objectives': [*choices, 'balanced']}, RouteObjectiveChoice)
            candidate = RouteObjectiveChoice.model_validate(raw).objective
            objective = candidate if candidate in choices else 'balanced'
        except (AgentError, TimeoutError, ValueError):
            objective = 'balanced'
        label = choices.get(objective, '均衡')
    elif not choices and any(word in (req.get('pace') or '') for word in ('舒适', '轻松', '少走', '慢游')):
        objective, label = 'comfort', '舒适度'
    else:
        objective, label = 'balanced', '均衡'
    return OptimizationPreference(primary_objective=objective,
        **getattr(route_policy.get(), objective).model_dump(), rationale=f'采用{label}路线策略权重。')


def haversine_km(left, right):
    return _haversine(left, right)


def dijkstra_path(nodes, edges, start, end, weight_key='weight'):
    """基于实测或估算的景点间路段计算 Dijkstra 最短路径。"""
    import heapq
    adjacency = {node: [] for node in nodes}
    for (left, right), edge in edges.items():
        weight = edge.get(weight_key)
        if weight is None:
            continue
        adjacency.setdefault(left, []).append((right, weight))
    queue = [(0., start, [start])]
    best = {start: 0.}
    while queue:
        cost, node, path = heapq.heappop(queue)
        if node == end:
            return cost, path
        if cost > best.get(node, float('inf')):
            continue
        for neighbor, edge_cost in adjacency.get(node, []):
            next_cost = cost+edge_cost
            if next_cost < best.get(neighbor, float('inf')):
                best[neighbor] = next_cost
                heapq.heappush(queue, (next_cost, neighbor, path+[neighbor]))
    return None, []


def held_karp_order(items, cost):
    """固定首站的开放式旅行商路径，适用于 n <= 9，复杂度为 O(n^2 * 2^n)。"""
    if len(items) <= 2:
        return list(items)
    start, rest = items[0], items[1:]
    n = len(rest)
    dp = {}
    for index, item in enumerate(rest):
        dp[(1 << index, index)] = (cost(start, item), (index,))
    for mask in range(1, 1 << n):
        for last in range(n):
            key = (mask, last)
            if key not in dp:
                continue
            current_cost, path = dp[key]
            for nxt in range(n):
                if mask & (1 << nxt):
                    continue
                next_mask = mask | (1 << nxt)
                candidate = current_cost + cost(rest[last], rest[nxt])
                next_key = (next_mask, nxt)
                if next_key not in dp or candidate < dp[next_key][0]:
                    dp[next_key] = (candidate, path+(nxt,))
    full = (1 << n)-1
    best_path = min((value for (mask, _), value in dp.items() if mask == full), key=lambda value: value[0])[1]
    return [start]+[rest[index] for index in best_path]


def greedy_time_window_order(items, cost, attractions, activities):
    """通过贪心策略选择下一站，之后再校验时间窗是否可行。"""
    if len(items) <= 2:
        return list(items)
    start = items[0]
    remaining = list(items[1:])
    ordered = [start]
    while remaining:
        next_item = min(remaining, key=lambda ident: (
            cost(ordered[-1], ident)+_interest_penalty(attractions.get(ident, {})), ident))
        ordered.append(next_item)
        remaining.remove(next_item)
    return ordered


def two_opt(items, cost):
    """反转部分路段以优化开放式路线，首站保持固定。"""
    result = list(items)
    improved = True
    while improved:
        improved = False
        for left in range(1, len(result)-1):
            for right in range(left+1, len(result)):
                candidate = result[:left]+list(reversed(result[left:right+1]))+result[right+1:]
                if _sequence_cost(candidate, cost) < _sequence_cost(result, cost)-1e-8:
                    result, improved = candidate, True
    return result


def _edge(left, right, matrix):
    return matrix.get((left, right)) or {
        'distance_km': None, 'duration_minutes': 30,
        'distance_source': 'unknown', 'time_source': 'planning_estimate'}


def _reschedule_day(day, order, attractions, matrix, transport, requirements):
    activities = [dict(row) for row in day.get('activities', [])]
    original_slots = [row for row in sorted(activities, key=_start)
                      if row.get('activity_type') == 'attraction']
    if len(original_slots) != len(order):
        return day, False, '景点数量与时间槽数量不匹配。'
    iterator = iter(order)
    by_attraction = {str(row['attraction_id']): row for row in original_slots}
    reordered = []
    for row in sorted(activities, key=_start):
        if row.get('activity_type') == 'attraction':
            attraction_id = next(iterator)
            attraction = attractions.get(attraction_id, {})
            row = {**by_attraction[attraction_id], 'start_time': row['start_time'], 'transport_to_next': None}
            row['attraction_id'] = attraction_id
            row['activity_name'] = attraction.get('name', row.get('activity_name', attraction_id))
            row['location'] = attraction.get('address') or row.get('location', '')
            row['description'] = attraction.get('description') or row.get('description', '')
            if attraction.get('duration_minutes'):
                row['estimated_duration'] = int(attraction['duration_minutes'])
                source_kind = attraction.get('duration_source', 'system_default')
                row['estimated_duration_source'] = 'model_estimate' if source_kind == 'planning_suggestion' else source_kind
            row['estimated_cost'], row['estimated_cost_source'] = ticket_price(attraction)
            row['estimated_cost_source'] = 'verified_reference' if row['estimated_cost'] is not None else 'unknown'
            row['_open_hours'] = attraction.get('opening_hours') or ''
        reordered.append(row)
    cursor = 8*60
    previous = None
    from app.agents.services.travel_windows import local_window
    bounds = local_window(transport.get('intercity_plan', {}), day.get('day'), requirements.get('days', 1))
    for activity in reordered:
        original_start = _to_minutes(activity.get('start_time', '08:00'))
        duration = int(activity.get('estimated_duration') or 0)
        start = max(cursor, original_start if activity.get('activity_type') != 'attraction' or previous is None else cursor)
        if activity.get('activity_type') == 'attraction':
            start = max(start, bounds[0])
            current = str(activity['attraction_id'])
            if previous is not None:
                edge = _edge(previous, current, matrix)
                public_minutes = edge.get('public_minutes', edge.get('duration_minutes'))
                if edge.get('public_verified') and public_minutes > route_policy.get().max_transit_minutes:
                    return day, False, f'相邻景点公共交通超过{route_policy.get().max_transit_minutes}分钟。'
                travel = int(edge.get('duration_minutes') or transport.get('transfer_minutes', 30))
                if not edge.get('public_verified'):
                    activity['notes'] = (activity.get('notes', '')+' 公共交通耗时待核实。').strip()
                start = max(start, cursor+travel+route_policy.get().transfer_buffer_minutes)
                activity['transport_to_next'] = None
            windows = opening_windows(activity.pop('_open_hours', ''))
            if windows:
                feasible_starts = [max(start, opens) for opens, closes in windows
                                   if max(start, opens)+duration <= closes]
                if not feasible_starts:
                    return day, False, f"{activity.get('activity_name')}在记录的开放时间窗内无法完成{duration}分钟游览。"
                start = min(feasible_starts)
            elif not activity.get('notes'):
                activity['notes'] = '营业时间未知，需出发前核实。'
            previous = current
            if start+duration > bounds[1]:
                return day, False, '优化后的景点安排与城际抵达/返程预留时段冲突。'
        elif activity.get('activity_type') == 'transport' and start != original_start:
            return day, False, '优化后的活动占用了已预留的城际出行时段。'
        activity['start_time'] = _format(start)
        activity['end_time'] = _format(start+duration)
        activity['time_slot'] = _slot(start)
        cursor = start+duration
        if cursor > 21*60:
            return day, False, '当日行程超过21:00舒适时间上限。'
    max_day_hours = float(requirements.get('max_daily_route_hours') or 12)
    if cursor-8*60 > max_day_hours*60:
        return day, False, f'当日总行程超过{max_day_hours:g}小时的舒适度上限。'
    return {**day, 'activities': reordered}, True, '行程满足已知景点时间窗和每日总时长限制。'


def _comparison(day, before, after, matrix, source, feasible, reason):
    before_distance, before_minutes = _sequence_metrics(before, matrix)
    after_distance, after_minutes = _sequence_metrics(after, matrix)
    edge_sources = {_edge(a,b,matrix).get('distance_source') for a,b in zip(after,after[1:])}
    time_sources = {_edge(a,b,matrix).get('time_source') for a,b in zip(after,after[1:])}
    return {
        'day': day['day'], 'before_attraction_ids': before, 'after_attraction_ids': after,
        'before_distance_km': before_distance, 'after_distance_km': after_distance,
        'before_travel_minutes': before_minutes, 'after_travel_minutes': after_minutes,
        'distance_source': _source_label(edge_sources), 'time_source': _source_label(time_sources),
        'feasible': feasible, 'reason': reason,
    }


def _sequence_metrics(items, matrix):
    edges = [_edge(left, right, matrix) for left,right in zip(items,items[1:])]
    distances = [row['distance_km'] for row in edges if row.get('distance_km') is not None]
    times = [row['duration_minutes'] for row in edges if row.get('duration_minutes') is not None]
    return (round(sum(distances), 2) if len(distances) == len(edges) else None,
            sum(times) if len(times) == len(edges) else None)


def _sequence_cost(items, cost):
    return sum(cost(left,right) for left,right in zip(items,items[1:]))


def _source_label(values):
    values = set(values)-{None,'unknown'}
    if not values:
        return 'unknown'
    if values == {'amap_mcp'}:
        return 'amap_mcp'
    if values == {'planning_estimate'}:
        return 'planning_estimate'
    return 'mixed'


def _sum_metric(rows, key):
    values = [row[key] for row in rows if row.get(key) is not None]
    return round(sum(values),2) if values else None


def _coordinates(attraction):
    location = attraction.get('location')
    if isinstance(location, dict):
        location = [location.get('longitude'), location.get('latitude')]
    if not isinstance(location, (list, tuple)) or len(location) != 2:
        return None
    try:
        lng, lat = float(location[0]), float(location[1])
    except (TypeError, ValueError):
        return None
    return (lng,lat) if -180 <= lng <= 180 and -90 <= lat <= 90 else None


def _legacy_detailed_days(itinerary, state):
    from datetime import date, timedelta
    req = state.get('requirements', {})
    try:
        start = date.fromisoformat(str(req['departure']))
    except (KeyError, ValueError, TypeError):
        return []
    attractions = {row['id']: row for row in state.get('destination', {}).get('attractions', [])}
    days = []
    for schedule in itinerary.get('days', []):
        day_no = int(schedule.get('day', 0))
        activities = []
        for visit in schedule.get('visits', []):
            attraction = attractions.get(visit.get('attraction_id'), {})
            duration = int(visit.get('duration', attraction.get('duration_minutes', 90)))
            start_time = visit.get('time', '09:00')
            start_minute = _to_minutes(start_time)
            end_minute = start_minute+duration
            ident = str(visit.get('attraction_id'))
            activities.append({
                'date': (start+timedelta(days=day_no-1)).isoformat(),
                'time_slot': _slot(start_minute), 'start_time': start_time,
                'end_time': _format(end_minute), 'activity_name': attraction.get('name', ident),
                'activity_type': 'attraction', 'attraction_id': ident, 'is_optional': visit.get('is_optional', False),
                'location': attraction.get('address', ''), 'description': attraction.get('description', ''),
                'estimated_duration': duration,
                'estimated_duration_source': 'model_estimate' if attraction.get('duration_source') == 'planning_suggestion'
                    else attraction.get('duration_source', 'system_default'),
                'estimated_cost': ticket_price(attraction)[0],
                'estimated_cost_source': ticket_price(attraction)[1],
                'notes': '', '_open_hours': attraction.get('opening_hours') or '',
            })
        days.append({'day': day_no, 'date': (start+timedelta(days=day_no-1)).isoformat(),
                     'activities': activities})
    return days


def _weighted_edge(left, right, matrix, weights, attractions, req):
    distances = [row.get('distance_km') for row in matrix.values() if row.get('distance_km') is not None]
    times = [row.get('duration_minutes') for row in matrix.values() if row.get('duration_minutes') is not None]
    max_distance, max_time = max(distances,default=1.) or 1., max(times,default=1.) or 1.
    for (edge_left, edge_right), edge in matrix.items():
        distance, duration = edge.get('distance_km'), edge.get('duration_minutes')
        d_score = distance/max_distance if distance is not None else 1.25
        t_score = duration/max_time if duration is not None else 1.25
        comfort = .1 if duration is not None and duration <= 20 else .35
        interest = _interest_penalty(attractions.get(edge_right, {}), req.get('interests', []))
        edge['weight'] = (weights['distance_weight']*d_score + weights['time_weight']*t_score
                          + weights['comfort_weight']*comfort + weights['interest_weight']*interest)
    shortest_cost, _ = dijkstra_path(attractions.keys(), matrix, left, right, 'weight')
    return shortest_cost if shortest_cost is not None else _edge(left, right, matrix).get('weight', 1.25)


def _interest_penalty(row, interests=()):
    if not interests:
        return 0.
    text = ' '.join(str(row.get(key) or '') for key in ('name','description','category','area')).casefold()
    return 0. if any(str(value).casefold() in text for value in interests) else .2


def _coordinates_and_matrix(attractions, transport_plan, transport_fallback):
    matrix = {}
    for leg in transport_plan.get('legs', []):
        left = next((ident for ident,row in attractions.items() if row.get('name') == leg.get('origin')),None)
        right = next((ident for ident,row in attractions.items() if row.get('name') == leg.get('destination')),None)
        if left and right and left != right:
            matrix[(left,right)] = {
                'distance_km': leg.get('distance'), 'duration_minutes': leg.get('duration'), 'public_minutes': transit_minutes(leg),
                'public_verified': transit_minutes(leg, verified_only=True) is not None,
                'distance_source': leg.get('distance_source',leg.get('source','unknown')),
                'time_source': leg.get('duration_source',leg.get('source','unknown')),
                'mode': leg.get('transport_mode'), 'weight': 0,
            }
    points = {ident:_coordinates(row) for ident,row in attractions.items()}
    mode = transport_fallback.get('mode','公共交通（规划估算）')
    ids=list(attractions)
    for index,left in enumerate(ids):
        for right in ids[index+1:]:
            if (left,right) not in matrix or (right,left) not in matrix:
                a,b=points.get(left),points.get(right)
                if a and b:
                    straight=haversine_km(a,b)
                    factor=1.15 if mode=='步行' else 1.35
                    speed=4.5 if mode=='步行' else 20 if any(x in mode for x in ('公交','地铁')) else 25
                    estimated = {'distance_km':round(straight*factor,2),
                        'duration_minutes':max(5,round(straight*factor/speed*60)),
                        'public_minutes':max(1,round(straight*1.3/20*60)),
                        'distance_source':'planning_estimate','time_source':'planning_estimate',
                        'mode':mode,'weight':0}
                else:
                    estimated = {'distance_km':None,'duration_minutes':transport_fallback.get('transfer_minutes',30),
                        'public_minutes':None,
                        'distance_source':'unknown','time_source':'planning_estimate','mode':mode,'weight':0}
                matrix.setdefault((left,right), dict(estimated))
                matrix.setdefault((right,left), dict(estimated))
    return matrix


def _start(activity):
    return activity.get('start_time','08:00')


def _to_minutes(value):
    return int(value[:2])*60+int(value[3:])


def _format(value):
    return f'{value//60:02d}:{value%60:02d}'


def _slot(value):
    return 'morning' if value < 11*60 else 'noon' if value < 14*60 else 'afternoon' if value < 17*60 else 'evening'
