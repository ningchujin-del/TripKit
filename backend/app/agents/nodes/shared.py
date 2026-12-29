from datetime import UTC, date, datetime, timedelta
from app.core.agent_policy import route_policy
from app.agents.services.context_compaction import handoff_for_prompt
from app.agents.services.route_policy import city_route_policy
from app.agents.services.ticket_evidence import ticket_price
from app.agents.services.itinerary_rules import opening_windows, open_on_weekday
from app.agents.services.preference_constraints import excluded_attraction, exclusion_uncertain, user_exclusion_text
from app.agents.services.itinerary_rules import (
    day_constraints, main_attraction, planning_area,
    current_route_observations, site_identity, transit_minutes,
)


def context(state, *keys):
    def compact(value):
        if isinstance(value, dict):
            return {k: compact(v) for k, v in value.items()
                    if k not in ('mcp_sources', 'mcp', 'map_data', 'paths', 'responses', 'photo', 'transit_observations')
                    and not (isinstance(v, str) and v.startswith('data:image/'))}
        if isinstance(value, list):
            return [compact(v) for v in value]
        return value
    result = {key: compact(state[key]) for key in ('requirements', 'task', 'requirement_analysis', 'review', 'itinerary_change', 'event_monitor', 'weather_analysis', 'event_constraints', *keys) if key in state}
    req = state['requirements']
    if handoff := handoff_for_prompt(state):
        result['context_handoff'] = handoff
    result['fixed_constraints'] = dict(nights=max(0, req['days']-1), per_person_budget_cny=req['budget'],
                                       total_budget_cny=req['budget']*req['people'], currency='CNY')
    result['route_policy'] = city_route_policy(req['destination'])
    if state.get('knowledge'):
        result['tourism_knowledge'] = compact(state['knowledge'])
    return result


def planner_context(state):
    """提供首轮规划所需的最小数据视图，以当前需求为准。"""
    req = state.get('requirements') or {}
    result = {
        'requirements': req,
        'requirement_analysis': state.get('requirement_analysis') or {},
        'user_input': state.get('user_input') or '',
        'fixed_constraints': dict(nights=max(0, req.get('days', 1)-1),
            per_person_budget_cny=req.get('budget'),
            total_budget_cny=(req.get('budget', 0) or 0)*(req.get('people', 0) or 0),
            currency='CNY'),
    }
    if handoff := handoff_for_prompt(state):
        result['context_handoff'] = handoff
    if state.get('memory_context'):
        preferences = (state['memory_context'].get('long_term_preferences') or {})
        explicit = preferences.get('explicitly_saved') or []
        if explicit:
            result['explicit_saved_preferences'] = explicit
    return result


def destination_context(state):
    """提供仅含相关证据的候选排序视图。"""
    analysis = state.get('requirement_analysis') or {}
    change = state.get('itinerary_change') or {}
    return {
        'requirements': state['requirements'],
        'requirement_analysis': {key: analysis[key] for key in ('preferences', 'constraints') if key in analysis},
        'itinerary_change': {key: change[key] for key in (
            'instruction', 'replan_days', 'add_attraction_names', 'remove_attraction_names',
            'excluded_attraction_ids') if key in change},
    }


def issue(code, message, nodes, severity='error'):
    return {'code': code, 'severity': severity, 'message': message[:1000], 'nodes': nodes}


def _verified_free_day(state, day_no):
    from app.agents.schemas.itinerary import ItineraryDay
    raw = next((row for row in state.get('itinerary', {}).get('detailed_days', []) if row.get('day') == day_no), None)
    if not raw:
        return False
    try:
        day = ItineraryDay.model_validate(raw)
    except ValueError:
        return False
    return (day.free_day and day.attraction_count == 0
            and not any(item.activity_type == 'attraction' for item in day.activities)
            and any(item.activity_type == 'rest' for item in day.activities))


def _transport_badge(value):
    if not isinstance(value, dict):
        return '交通待核实'
    mode = value.get('mode') or '方式待核实'
    minutes = value.get('estimated_minutes')
    if minutes is None:
        return str(mode) + ' · 耗时待核实'
    label = '实测' if value.get('source') == 'verified_tool' else '估算'
    return f'{mode} · {label}{minutes}分钟'


def build_days(state):
    """根据审核结果渲染，已校验的费用和用户输入按原值保留。"""
    attractions = {row['id']: row for row in state['destination']['attractions']}
    req, rates = state['requirements'], state['budget']
    budget_days = {row['day']:row for row in state.get('budget_plan', {}).get('daily_costs', [])}
    result = []
    for schedule in sorted(state['itinerary']['days'], key=lambda row: row['day']):
        day_index = schedule['day']-1
        stamp = (date.fromisoformat(req['departure'])+timedelta(days=day_index)).isoformat()
        detailed_day = next((row for row in state['itinerary'].get('detailed_days', [])
            if row.get('day') == schedule['day']), {})
        activity_by_id = {str(row.get('attraction_id')): row for row in detailed_day.get('activities', [])
            if row.get('activity_type') == 'attraction' and row.get('attraction_id') is not None}
        stops = []
        for index, visit in enumerate(schedule['visits']):
            attraction = attractions.get(visit['attraction_id'])
            if attraction is None:
                continue
            stops.append({'id': f"day{schedule['day']}-{index}-{attraction['id']}",
                'attractionId': attraction.get('attraction_id'),
                'name': attraction['name'], 'address': attraction['address'], 'description': attraction['description'],
                'time': visit['time'], 'duration': visit['duration'], 'cost': attraction['ticket_cny'],
                'transportToNext': _transport_badge(activity_by_id.get(str(visit['attraction_id']), {}).get('transport_to_next')),
                'image': attraction.get('image_url') or '/images/planner/place-illustration.svg',
                'imageKind': attraction.get('image_kind', 'source_photo') if attraction.get('image_url') else 'illustration',
                'imageSource': (attraction.get('image_source') or '待核实') if attraction.get('image_url') else 'CityArtwork',
                'x': [70,40,65,30,75,45][index%6], 'y': [20,40,60,78,38,68][index%6], 'area': attraction['area'],
                'costSource': 'regional_database'})
            facts_source = attraction.get('catalog_source', 'pgvector')
            stops[-1].update(costSource=facts_source, citation_ids=attraction.get('citation_ids', []),
                opening_hours=attraction.get('opening_hours', ''), contact_phone=attraction.get('contact_phone', ''),
                factsSource=facts_source, sourceUrl=attraction.get('source_url', ''), durationSource='planning_suggestion')
            amount, status = ticket_price(attraction)
            # 保留旧版攻略和地图接口使用的数值字段。
            stops[-1].update(costKnown=amount is not None, costStatus=status, cost=amount if amount is not None else 0.)
            if visit.get('is_optional'):
                stops[-1]['isOptional'] = True
            if attraction.get('photo'):
                stops[-1]['photo'] = attraction['photo']
            if attraction.get('location_source') == 'amap_mcp':
                stops[-1].update(location=attraction['location'], poiId=attraction.get('poi_id', ''), locationSource='amap_mcp')
        weather = state['weather']['days'].get(stamp, {'label': '暂无预报', 'low': None, 'high': None, 'rain': None})
        result.append({'id': f"day-{schedule['day']}", 'date': stamp, 'title': ' → '.join(s['name'] for s in stops) or '休息与自由安排', 'stops': stops,
            'journey': [{key: activity.get(key) for key in ('activity_name', 'start_time', 'end_time', 'location', 'notes')}
                for detail in state['itinerary'].get('detailed_days', []) if detail.get('day') == schedule['day']
                for activity in detail.get('activities', []) if activity.get('activity_type') == 'transport'],
            'freeDay': not stops and _verified_free_day(state, schedule['day']),
            'notice': '本轮可行景点安排不足（受资料、可用日期或出行窗口限制），当日留作休息与自由安排，未推荐额外景点。' if not stops else '',
            'hotel': (rates['hotel_stay']['nightly_allocations'][day_index] if rates.get('hotel_stay') else rates['hotel_per_night']) if day_index < req['days']-1 else 0,
            'food': rates['food_per_day'], 'food_guidance': state.get('food', {}).get('meal_guidance', []),
            'dietary_constraints': state.get('food', {}).get('dietary_constraints', []), 'transport': rates['transport_per_day'], 'weather': weather,
            'routes': [{'from': left['name'], 'to': right['name'], 'minutes': state['transport']['transfer_minutes'],
                        'mode': state['transport']['mode'], 'estimated': True}
                       for left, right in zip(stops, stops[1:])]})
        # 预览和账本使用相同的每日实际分摊，包括机动金。
        if daily := budget_days.get(schedule['day']):
            result[-1]['budgetTotal'] = daily['estimated_total_cost']
            for key in ('hotel', 'food', 'transport', 'other'):
                result[-1][key] = daily[key+'_cost']['per_person']
    return result


def deterministic_issues(state):
    req, schedules = state['requirements'], state['itinerary']['days']
    issues = []
    if sorted(row['day'] for row in schedules) != list(range(1, req['days']+1)):
        issues.append(issue('day_count', '每日行程必须完整覆盖用户指定天数，且日序不能重复。', ['itinerary']))
    candidates = {row['id']: row for row in state['destination']['attractions']}
    excluded_ids = set((state.get('itinerary_change') or {}).get('excluded_attraction_ids', []))
    for schedule in schedules:
        for visit in schedule['visits']:
            if visit['attraction_id'] in excluded_ids:
                attraction = candidates.get(visit['attraction_id'], {})
                attraction_name = attraction.get('name') or visit['attraction_id']
                issues.append({**issue('excluded_attraction_reused',
                    f"第{schedule['day']}天重新安排了本次调整明确排除的旧景点“{attraction_name}”。",
                    ['destination', 'itinerary']), 'day': schedule['day'],
                    'attraction_id': visit['attraction_id'],
                    'evidence': '该景点编号位于当前调整的 excluded_attraction_ids 中。'})
    from app.agents.services.travel_windows import intercity_plan, local_window
    journey = state['transport'].get('intercity_plan') or intercity_plan(req)
    detailed = {day['day']: day for day in state['itinerary'].get('detailed_days', [])}
    classified = [(row['day'], [visit['attraction_id'] for visit in row['visits'] if not visit.get('is_optional')],
                   [visit['attraction_id'] for visit in row['visits'] if visit.get('is_optional')]) for row in schedules]
    areas = {ident: planning_area(row, req['destination']) for ident, row in candidates.items()}
    eligible = {ident for ident, row in candidates.items()
                if main_attraction(row.get('category'), row.get('typecode'), row['name'])}
    sites = {ident: site_identity(req['destination'], row['name'], row.get('poi_id')) for ident, row in candidates.items()}
    for code, day_no, message in day_constraints(classified, areas, eligible, req['days'], sites):
        issues.append({**issue(code, message, ['itinerary']), 'day': day_no, 'evidence': message})
    seen = set()
    for row in schedules:
        if journey.get('required'):
            start_bound, end_bound = local_window(journey, row['day'], req['days'])
            if row['day'] in (1, req['days']) and not any(
                    item.get('activity_type') == 'transport' for item in detailed.get(row['day'], {}).get('activities', [])):
                issues.append(issue('intercity_reservation_missing', f"第{row['day']}天缺少城际出行预留安排。", ['transport', 'itinerary']))
        if not row['visits']:
            if _verified_free_day(state, row['day']):
                issues.append(issue('verified_free_day', f"第{row['day']}天已核验景点资料不足，保留休息与自由安排，未补造景点。", ['destination'], 'warning'))
            else:
                issues.append(issue('empty_itinerary_day', f"第{row['day']}天缺少有效安排。", ['itinerary']))
        end, areas = None, set()
        for visit in row['visits']:
            attraction = candidates.get(visit['attraction_id'])
            if attraction is None:
                issues.append(issue('missing_attraction', '行程引用了不存在的景点。', ['itinerary']))
                continue
            if visit['attraction_id'] in seen:
                issues.append(issue('duplicate_visit', '多日行程重复安排了相同景点，请调整景点分配。', ['itinerary']))
            seen.add(visit['attraction_id'])
            areas.add(attraction['area'])
            hour, minute = map(int, visit['time'].split(':'))
            start = hour*60+minute
            if end is not None and start < end:
                issues.append(issue('time_conflict', f"第 {row['day']} 天活动时间冲突或未留足交通时间。", ['itinerary', 'transport']))
            end = start+visit['duration']
            if journey.get('required') and (start < start_bound or end > end_bound):
                issues.append(issue('intercity_window_conflict', f"第{row['day']}天景点安排占用了城际抵达或返程预留时段。", ['itinerary', 'transport']))
            if start < 6*60 or end > 23*60:
                issues.append(issue('day_hours', '活动应在 06:00–23:00 内完成。', ['itinerary']))
            hours = str(attraction.get('opening_hours') or '').strip()
            windows = opening_windows(hours)
            stamp = date.fromisoformat(req['departure']) + timedelta(days=row['day']-1)
            if not open_on_weekday(hours, stamp) or (windows and not any(
                    start >= opens and end <= closes for opens, closes in windows)):
                issues.append({**issue('opening_time_violation', f"{attraction['name']}安排时间不在已知开放窗口内。",
                                       ['itinerary', 'destination']),
                               'day': row['day'], 'attraction_id': visit['attraction_id'], 'evidence': hours[:500]})
        if len(areas) > 3:
            # 行政区数量无法用来判断是否越过市界或路线是否过长。
            issues.append(issue('route_scattered', '当天游览区域较多，请关注交通衔接；同城跨区和较长路线不限制规划。', ['transport'], 'warning'))
    rendered = build_days(state)
    # 餐饮与休息都占用时间。
    # 按最终查询的路段耗时复核，并按路线策略保留机动时间。
    legs = {(leg.get('day'), leg.get('origin'), leg.get('destination')): leg
            for leg in state.get('transport_plan', {}).get('legs', [])}
    observations = current_route_observations(state)
    for schedule in schedules:
        day_no = schedule['day']
        activities = detailed.get(day_no, {}).get('activities', [])
        visits = [item for item in activities if item.get('activity_type') == 'attraction']
        minute = lambda value: int(value[:2])*60+int(value[3:])
        if not visits:
            visits = [dict(activity_name=candidates[visit['attraction_id']]['name'], start_time=visit['time'],
                           end_time=visit['time'], duration=visit['duration'])
                      for visit in schedule.get('visits', []) if visit['attraction_id'] in candidates]
        for stop in visits:
            attraction = candidates.get(stop.get('attraction_id'), {})
            text = user_exclusion_text(state)
            if exclusion_uncertain(attraction, text):
                issues.append({**issue('preference_unverified',
                    f'第{day_no}天{stop["activity_name"]}类别和简介不足，是否符合用户排除要求待核实',
                    ['destination'], 'warning'), 'day': day_no, 'attraction_id': stop.get('attraction_id'),
                    'evidence': '景点类别和简介缺失，排除要求核验状态为 unknown。'})
            if excluded_attraction(attraction, text):
                issues.append({**issue('excluded_attraction', f'第{day_no}天{stop["activity_name"]}与用户排除要求冲突',
                                       ['itinerary']), 'day': day_no, 'attraction_id': stop.get('attraction_id')})
        for left, right in zip(visits, visits[1:]):
            leg = legs.get((day_no, left['activity_name'], right['activity_name']))
            public_minutes = transit_minutes(leg, verified_only=True)
            if public_minutes is None:
                stamp = (date.fromisoformat(req['departure'])+timedelta(days=day_no-1)).isoformat()
                observed = next((edge for edge in reversed(observations)
                    if edge.get('origin') == left['activity_name'] and edge.get('destination') == right['activity_name']
                    and edge.get('date') == stamp), None)
                if observed:
                    public_minutes = observed['minutes']
            pair = f'{left["activity_name"]} → {right["activity_name"]}'
            if public_minutes is None or public_minutes > route_policy.get().max_transit_minutes:
                code = 'public_transit_unverified' if public_minutes is None else 'public_transit_too_long'
                evidence = '公共交通耗时待核实' if public_minutes is None else f'公共交通耗时{public_minutes}分钟，超过{route_policy.get().max_transit_minutes}分钟'
                # 缺少实时路段数据只能提示核实，不能因数据源暂时不可用触发整轮重排。
                severity = 'warning' if public_minutes is None else 'error'
                issues.append({**issue(code, f'第{day_no}天 {pair}：{evidence}，请更换可核实的相邻景点。', ['itinerary'], severity),
                               'day': day_no, 'evidence': f'{pair}：{evidence}'})
            if not leg or leg.get('duration') is None:
                continue
            start, end = minute(left['end_time']) + left.get('duration', 0), minute(right['start_time'])
            occupied = sum(max(0, min(end, minute(item['end_time']))-max(start, minute(item['start_time'])))
                           for item in activities if item.get('activity_type') in ('meal', 'rest'))
            if end-start-occupied < leg['duration']+route_policy.get().transfer_buffer_minutes:
                issues.append({**issue('insufficient_transfer_buffer',
                    f'第{day_no}天从{left["activity_name"]}到{right["activity_name"]}未留足交通与{route_policy.get().transfer_buffer_minutes}分钟机动时间，请减少活动或调整时段。',
                    ['route_optimizer', 'itinerary']), 'day': day_no,
                    'attraction_id': right.get('attraction_id'),
                    'evidence': f'{pair}，实测交通{leg["duration"]}分钟，另需{route_policy.get().transfer_buffer_minutes}分钟机动时间'})
    if journey.get('required') and not journey.get('schedule_verified'):
        issues.append(issue('intercity_confirmation_required', journey['notice'], ['transport'], 'warning'))
    unknown = sorted({s['name'] for day in rendered for s in day['stops'] if not s.get('costKnown', True)})
    if unknown:
        issues.append(issue('ticket_price_unknown', '以下景点未提供门票价格，当前预算暂未计入其门票，请出行前核实：'+'、'.join(unknown), ['destination','budget'], 'warning'))
    budget_plan = state.get('budget_plan') or {}
    estimate = budget_plan.get('estimated_total_cost')
    group_limit = budget_plan.get('total_budget', req['budget']*req['people'])
    if estimate is None:
        estimate = sum(day['hotel']+day['food']+day['transport']+sum(stop['cost'] for stop in day['stops']) for day in rendered)*req['people']
    if estimate > group_limit+0.01:
        per_person_estimate = estimate/req['people']
        issues.append(issue('over_budget', f'团队预估 ¥{estimate:.2f}（人均 ¥{per_person_estimate:.2f}）超出团队预算 ¥{group_limit:.2f}。'
            + ('；预算优化建议：'+'；'.join((budget_plan.get('optimization_suggestions') or [])[:4]) if budget_plan.get('optimization_suggestions') else ''),
            ['budget', 'accommodation', 'itinerary']))
    if budget_plan:
        components = ('transport_cost', 'hotel_cost', 'ticket_cost', 'food_cost', 'other_cost')
        component_sum = sum(float((budget_plan.get(key) or {}).get('amount') or 0) for key in components)
        if abs(component_sum-float(estimate)) > max(1.0, float(estimate)*0.005):
            issues.append(issue('budget_calculation_mismatch', '分类费用与预算总额之间存在明显差异，请重新核算。', ['budget']))
        if estimate > group_limit+0.01 and not any(row['code'] == 'over_budget' for row in issues):
            issues.append(issue('over_budget', f'程序核算总费用 ¥{estimate:.2f} 超出团队预算 ¥{group_limit:.2f}。', ['budget']))
    if req['days'] > 1 and state['budget']['hotel_per_night'] <= 0:
        issues.append(issue('missing_accommodation_cost', '多日行程住宿费用缺失，金额待核实；不按零成本计入。', ['accommodation', 'budget'], 'warning'))
    if state['accommodation'].get('price_calculation'):
        issues.append(issue('hotel_reference_price', '住宿按查询到的酒店参考价、完整套餐份数及房间数计算，指定日期房态、房型容量、税费及加价规则尚未核实。', ['accommodation', 'budget'], 'warning'))
    if budget_plan.get('food_cost', {}).get('source', 'unknown') == 'unknown':
        issues.append(issue('missing_food_cost', '餐饮费用缺失，金额待核实；不按零成本计入。', ['budget'], 'warning'))
    if state['weather']['status'] != 'available':
        issues.append(issue('weather_unavailable', state['weather']['notice'], ['weather'], 'warning'))
    if state.get('event_monitor'):
        from app.agents.services.travel_risks import TravelRiskCheck
        from app.agents.schemas.travel_events import EventFeedResult
        monitor = state['event_monitor']
        current = TravelRiskCheck.evaluate(state, EventFeedResult(
            status=monitor['status'], checked_at=monitor['checked_at'], events=monitor.get('events', []),
            sources=monitor.get('sources', []), notice=monitor['notice']))
        for impact in current.impacts:
            if impact.requires_replan:
                issues.append(issue('travel_event_conflict', impact.reason,
                                    ['transport', 'itinerary'] if impact.kind == 'transport_disruption' else ['itinerary']))
        if monitor['status'] != 'available':
            issues.append(issue('event_monitor_unavailable', monitor['notice'], ['destination', 'transport'], 'warning'))
    if state.get('weather_analysis'):
        from app.agents.services.travel_risks import itinerary_slots
        avoid = {(row['date'], row['attraction_id']) for row in
                 state['weather_analysis'].get('attraction_suitability', []) if row['suitability'] == 'avoid'}
        for slot in itinerary_slots(state):
            if (slot['start'].date().isoformat(), slot['id']) in avoid:
                issues.append(issue('weather_risk_conflict', '严重天气风险下仍安排了已核实的室外活动。', ['itinerary']))
    infeasible_routes = (state.get('route_optimization') or {}).get('infeasible_days', [])
    for row in infeasible_routes:
        issues.append(issue('route_optimization_infeasible', f"第{row.get('day', '?')}天路线未能满足约束：{row.get('reason', '原因未知')}", ['route_optimizer', 'itinerary'], 'warning'))
    issues.append(issue('estimates_need_confirmation', '门票、住宿费用及行程预留时间为预估，出行前需核实。地图地点和导航仅以高德实际返回结果为准。', ['destination', 'transport', 'accommodation'], 'warning'))
    tool_report = state.get('knowledge', {}).get('tool_report')
    if tool_report and tool_report.get('status') not in ('available',):
        issues.append(issue('supplement_unavailable', tool_report.get('notice') or '未获取到额外景点，使用已有证据安排', ['destination'], 'warning'))
    return issues


def make_final(state, writing):
    from app.agents.services.presentation import public_text
    issues = state['review']['issues']
    unresolved = [row for row in issues if row['severity'] == 'error']
    days = build_days(state)
    available = {row['citation'] for row in state.get('knowledge', {}).get('sources', [])}
    used_citations = {citation for day in days for stop in day['stops'] for citation in stop.get('citation_ids', [])}
    from app.agents.provider import AgentError
    # 存在结构缺陷的行程即使降级也不能保存为可展示的攻略。
    req = state['requirements']
    degraded = list(dict.fromkeys(state.get('degraded_fields', [])))
    if state.get('critic_exhausted'):
        degraded.append('审核未完全通过')
    if unresolved:
        degraded.extend(row['message'] for row in unresolved[:3])
    degraded = list(dict.fromkeys(degraded))
    reports = {**state['transport'].get('mcp_sources', {}), **state['accommodation'].get('mcp_sources', {}), **({'weather': state['weather']['mcp']} if state['weather'].get('mcp') else {}),
        **({state['knowledge']['tool_report'].get('service', 'douyin'): state['knowledge']['tool_report']}
           if state.get('knowledge', {}).get('tool_report') else {})}
    external = {key: {**value, 'responses': [{**item, 'text': item['text'][:1200]} for item in value.get('responses', [])[:2]]}
                for key, value in reports.items()}
    for value in external.values():
        value.pop('hotels', None)  # 酒店建议只保留一份标准结果。
    if len(days) != req['days'] or any(not day['stops'] and not day['freeDay'] for day in days) or not any(day['stops'] for day in days) or sorted(row['day'] for row in state['itinerary']['days']) != list(range(1, req['days']+1)):
        raise AgentError('重试后行程结构仍不完整，未保存无效攻略；请调整需求后重试')
    if (not used_citations or not used_citations <= available
            or not set(writing.get('cited_source_ids', [])) <= available):
        raise AgentError('生成结果缺少有效引用或引用了未检索到的资料，未保存攻略')
    return {'title': writing['title'], 'summary': writing['summary'], 'tips': writing['tips'],
        'requirements': req, 'days': days, 'updatedAt': datetime.now(UTC).isoformat(), 'source': 'agents',
        'budgetPlan': state.get('budget_plan', {}),
        'detailedItinerary': state['itinerary'].get('detailed_days', []),
        'quality': 'degraded' if degraded or state['review'].get('method') == 'program' or any(row['code']=='ai_review_unavailable' for row in issues) else 'passed', 'degraded': degraded, 'review': state['review'],
        'reviewHistory': state.get('review_history', []),
        'weatherAnalysis': state.get('weather_analysis', {}),
        'eventMonitor': state.get('event_monitor', {}),
        'eventHistory': state.get('event_history', []),
        'adjustmentHistory': state.get('adjustment_history', []),
        'revision': state['revision'], 'warnings': list(dict.fromkeys([*(public_text(row['message']) for row in issues), *degraded])),
        'accommodation': {k:v for k,v in state['accommodation'].items() if k!='mcp_sources'}, 'transportAdvice': {k:v for k,v in state['transport'].items() if k!='mcp_sources'},
        'budgetAdvice': state['budget'], 'weatherSource': {k:v for k,v in state['weather'].items() if k!='mcp'},
        'externalServices': external,
        'foodAdvice': state.get('food', {}),
        'transportPlan': state.get('transport_plan', {}),
        'railPlan': state.get('rail_plan') or state.get('transport', {}).get('rail_plan', {}),
        'routeOptimization': state.get('route_optimization', {}),
        'requirementSummary': state.get('requirement_analysis', {}),
        'knowledgeRetrieval': {k: v for k, v in state.get('knowledge', {}).items() if k != 'sources'},
        'knowledgeSources': [dict(row, cited=row['citation'] in writing.get('cited_source_ids', []))
                             for row in state.get('knowledge', {}).get('sources', [])],
        'grounding': {'mode': 'evidence_only', 'storage': state.get('knowledge', {}).get('storage', 'pgvector'), 'citations_required': True,
                      'notice': '景点来自本地检索资料或带原始链接且经同城位置核验的工具结果；社交内容为来源摘录。顺序与时长为建议，未知信息不补造。'},
        'provenance': {'workflow': 'LangGraph', 'scenic_facts': state.get('knowledge', {}).get('storage', 'pgvector'), 'prices': 'budget_ledger', 'routes': 'tool_or_planning_estimate',
                       'images': 'source_photo_or_labeled_illustration', 'weather': state['weather']['source']}}
