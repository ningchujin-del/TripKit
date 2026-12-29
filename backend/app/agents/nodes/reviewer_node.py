"""审核节点同时运行确定性规则和独立的语义评估。"""
import asyncio
import re
from copy import deepcopy
from pydantic import RootModel
from app.agents.contract import Agent, AgentExecutionError
from app.agents.schemas.critic import CriticAssessment, CriticInput
from app.agents.state import Issue, ReviewResult
from .shared import deterministic_issues, build_days
from app.agents.services.route_policy import city_route_policy, is_distance_advice
from app.agents.services.reflection import fingerprint
from app.agents.services.itinerary_rules import RULE_CODES, transit_minutes
from app.agents.services.preference_constraints import exclusion_uncertain, requires_semantic_review, user_exclusion_text
from app.agents.tools.tool_registry import LocalTool


class _SemanticReviewer(Agent[CriticInput, CriticAssessment]):
    name = 'Reviewer'  # 保留已有客户端依赖的持久化事件键和模型键。
    responsibility = '结合用户要求审核攻略语义质量，提出有责任节点的问题和修正建议。'
    input_schema = CriticInput
    output_schema = CriticAssessment
    prompt_file = 'critic.txt'


AUDIT_ROUTE = LocalTool('guide.audit', RootModel[dict], RootModel[list[Issue]],
                        lambda data: deterministic_issues(data.root))


async def reviewer(state, runtime):
    registry = getattr(runtime, 'tools', None)
    checked = registry.invoke_local('reviewer', AUDIT_ROUTE.name, state) if registry else AUDIT_ROUTE.invoke(state)
    issues = checked.model_dump(mode='json')
    if can_program_review(state):
        return program_review(state, issues)
    return await review_with_model(state, runtime, issues)


def program_review(state, issues=None):
    if issues is None:
        issues = deterministic_issues(state)
    update = _review_update(state, issues, {}, [])
    update['review'].update(method='program', semantic_review_status='unavailable')
    return update


def can_program_review(state):
    text = user_exclusion_text(state)
    active = {str(visit['attraction_id']) for day in state.get('itinerary', {}).get('days', [])
              for visit in day.get('visits', [])}
    uncertain = any(exclusion_uncertain(row, text) for row in state.get('destination', {}).get('attractions', [])
                    if str(row.get('id')) in active)
    return not requires_semantic_review(text) and not uncertain


async def review_with_model(state, runtime, checked_issues=None):
    checked = build_days(state)
    budget_plan = state.get('budget_plan', {})
    per_person = budget_plan.get('per_person_cost')
    if per_person is None:
        per_person = sum(d['hotel']+d['food']+d['transport']+sum(s['cost'] for s in d['stops']) for d in checked)
    # 每个节点只审核一份标准结果。
    # 旧版 budget 包含一份完整预算副本，hotel_plan 也重复保存住宿记录，重复传入可能耗尽两日行程的上下文。
    state_fields = ('requirements', 'event_monitor', 'weather_analysis', 'event_constraints',
        'destination', 'transport', 'transport_plan', 'weather', 'accommodation', 'food',
        'budget_plan', 'itinerary', 'route_optimization', 'knowledge')
    data = {key: state[key] for key in state_fields if key in state}
    change = state.get('itinerary_change') or {}
    if change:
        data['itinerary_change'] = {key: change[key] for key in (
            'replan_days', 'excluded_attraction_ids', 'replaced_attractions') if key in change}
    active = {row['attraction_id'] for day in data.get('itinerary', {}).get('days', []) for row in day.get('visits', [])}
    destination = data.get('destination') or {}
    selected = [row for row in destination.get('attractions', []) if row['id'] in active]
    data['destination'] = {
        'advice': destination.get('advice'),
        'attractions': [{key: value for key, value in row.items() if key not in ('image_url', 'image_source', 'photo')}
                        for row in selected],
    }
    citations = {citation for row in selected for citation in row.get('citation_ids', [])}
    data['tourism_knowledge'] = {'sources': [
        {key: row.get(key) for key in ('citation', 'title', 'kind', 'url', 'region')}
        for row in (data.get('tourism_knowledge') or {}).get('sources', []) if row.get('citation') in citations
    ]}
    hotel = data.get('accommodation') or {}
    data['accommodation'] = {key:value for key,value in hotel.items() if key not in ('hotel_plan','hotels')}
    data['transport_plan'] = {**data.get('transport_plan',{}),
        'legs':[{**{key:value for key,value in leg.items() if key != 'alternatives'},
                 'public_transit_minutes': transit_minutes(leg)}
                for leg in (data.get('transport_plan') or {}).get('legs',[])]}
    audit_budget = dict(data.get('budget_plan') or {})
    audit_budget['line_items'] = [{
        **{key:line.get(key) for key in ('id','category','day','item_name','amount','source','included_in_total')},
        'evidence':[{key:ref.get(key) for key in ('provider','record_id','field','quoted_amount','fetched_at','citation_id')}
                    for ref in line.get('evidence',[])]
        } for line in audit_budget.get('line_items',[])]
    # 公式说明和提示文案保留在账本回执中，审核时每笔只读取一次金额、来源标识和时间戳。
    data['budget_plan'] = audit_budget
    # 根据当前计划的证据审核，历史模型意见仅供查阅。
    data.pop('review', None)
    data.pop('memory_context', None)
    data.pop('context_handoff', None)  # 对当前事实独立复核，避免沿用前次决定。
    data['verified_totals'] = dict(per_person_cny=per_person, per_person_limit_cny=state['requirements']['budget'],
        group_cny=budget_plan.get('estimated_total_cost', per_person*state['requirements']['people']),
        group_limit_cny=budget_plan.get('total_budget', state['requirements']['budget']*state['requirements']['people']),
        nights=max(0, state['requirements']['days']-1))
    if checked_issues is None:
        checked_issues = deterministic_issues(state)
    data['program_checks'] = checked_issues
    data['review_contract'] = {
        'soft_preferences_are_warnings': True,
        'unknown_timetables_are_not_verified_impossible': True,
        'error_requires_concrete_evidence': True,
        'destination_only_planning_windows': state['transport'].get('intercity_plan', {}),
        'same_city_has_no_distance_limit': True,
        'distance_and_district_count_are_advice_only': True,
        'main_areas_must_be_distinct_across_days': True,
        **city_route_policy(state['requirements']['destination']),
    }
    assessments = await _assess(data, runtime)
    combined = checked_issues+[row for assessment in assessments
        for row in _verified_semantic_issues(assessment, checked_issues, state)]
    unique = {(row['code'], row['message']): row for row in combined}
    scores = {key: min(getattr(assessment, key) for assessment in assessments) for key in (
        'requirement_score', 'budget_score', 'time_score', 'route_score', 'information_score')}
    suggestions = list(dict.fromkeys(item for assessment in assessments for item in assessment.suggestions))
    update = _review_update(state, list(unique.values()), scores, suggestions)
    update['review'].update(method='model_and_program', semantic_review_status='completed',
                           semantic_review_batches=len(assessments))
    return update


async def _assess(data, runtime):
    agent = _SemanticReviewer(runtime.model)
    try:
        return [await agent.execute(data)]
    except AgentExecutionError as error:
        if error.code not in ('context_budget_exceeded', 'ContextBudgetExceeded'):
            raise
        days = data.get('itinerary', {}).get('days', [])
        if len(days) <= 1:
            raise
    await runtime.emit('node_retry', {'node': 'reviewer', 'status': 'running',
        'message': '正在分批核对每日安排与全程费用', 'attempt': 1})
    slots = asyncio.Semaphore(3)

    async def assess_day(day):
        batch = _day_review(data, day['day'])
        key = fingerprint(batch)
        async with slots:
            if key not in runtime.review_assessments:
                runtime.review_assessments[key] = await agent.execute(batch)
            return runtime.review_assessments[key]

    tasks = [asyncio.create_task(assess_day(day)) for day in days]
    try:
        return await asyncio.gather(*tasks)
    finally:
        for task in tasks:
            if not task.done():
                task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)


def _day_review(data, day_no):
    result = deepcopy(data)
    itinerary = result['itinerary']
    result['whole_trip'] = {'days': deepcopy(itinerary['days']),
        'attractions': [{key: row.get(key) for key in ('id', 'name', 'area', 'district', 'adcode', 'business_area', 'region', 'typecode')}
                       for row in result.get('destination', {}).get('attractions', [])]}
    itinerary['days'] = [row for row in itinerary['days'] if row['day'] == day_no]
    itinerary['detailed_days'] = [row for row in itinerary.get('detailed_days', []) if row['day'] == day_no]
    stamp = next((str(row['date']) for row in itinerary['detailed_days'] if row.get('date')), None)
    for key, lists in (('budget_plan', ('daily_costs', 'line_items')),
                       ('food', ('daily_meals',)), ('transport_plan', ('legs',)),
                       ('route_optimization', ('days', 'infeasible_days'))):
        for field in lists:
            if field in result.get(key, {}):
                result[key][field] = [row for row in result[key][field]
                                      if row.get('day') in (None, day_no)]
    if stamp:
        forecast = result.get('weather', {})
        if isinstance(forecast.get('days'), dict):
            forecast['days'] = {key: row for key, row in forecast['days'].items() if key == stamp}
        analysis = result.get('weather_analysis', {})
        for key in ('days', 'attraction_suitability'):
            if key in analysis:
                analysis[key] = [row for row in analysis[key] if str(row.get('date', stamp)) == stamp]
    result['review_scope'] = {'day': day_no, 'whole_trip_days': data['requirements']['days'],
        'instructions': '本批核对指定日期；全程需求、费用总额及跨天景点安排同时提供。'
                        '其他日期的详细资料由其他批次审核，不得将分批输入误判为缺少日期或漏算费用。'
                        '核对跨天硬约束与重复景点，保留每条问题的具体日期及证据。'}
    return result


def _verified_semantic_issues(assessment, checked, state=None):
    """模型建议不能覆盖实测事实或添加硬性约束。"""
    hard = {row['code'] for row in checked if row['severity'] == 'error'}
    result = []
    for item in assessment.issues:
        row = item.model_dump(mode='json')
        category, code = row['category'], row['code'].lower()
        if code in RULE_CODES:
            continue
        if row['severity'] == 'error':
            soft = (category in ('preference', 'data_gap') or 'preference' in code
                    or (state is not None and can_program_review(state)
                        and bool(re.search(r'兴趣|偏好|旅行风格', row['message'] + row['evidence'])))
                    or (row['code'] not in hard and is_distance_advice(row)))
            opening = category == 'opening_hours' or 'opening' in code or 'closed_day_not_noted' in code
            journey = category == 'intercity' or any(word in code for word in ('arrival', 'departure', 'return', 'intercity'))
            advice_only = (state is not None and can_program_review(state) and row['code'] not in hard
                and category in ('requirement', 'content_conflict') and any(word in row['evidence'] for word in (
                    'optimization_suggestions', 'destination.advice', 'transport.advice', '预算优化建议')))
            budget = category == 'budget' or code in ('over_budget', 'budget_calculation_mismatch')
            if (soft or advice_only or (opening and 'opening_time_violation' not in hard)
                    or (journey and not hard & {'intercity_window_conflict', 'intercity_reservation_missing'})
                    or (budget and not hard & {'over_budget', 'budget_calculation_mismatch', 'missing_accommodation_cost', 'missing_food_cost'})):
                row['severity'] = 'warning'
            elif not row['evidence'] and row['code'] not in hard:
                # 缺乏依据的语义判断保留给用户确认，避免触发持续返工。
                # 程序检测到的规则问题继续保留。
                row['severity'] = 'warning'
        result.append(row)
    return result


def _review_update(state, issues, assessment, suggestions):
    # 审核问题较多时，按展示上限裁减，避免输出校验失败。
    if len(issues) > 30:
        ordered = sorted(issues, key=lambda row: row['severity'] != 'error')
        extra = ordered[29:]
        issues = ordered[:29]+[dict(code='additional_review_issues',
            severity='error' if any(row['severity'] == 'error' for row in extra) else 'warning',
            message=f'另有{len(extra)}项审核问题待处理，请先修复已列出的具体问题。',
            nodes=sorted({node for row in extra for node in row['nodes']}))]
    errors = [row for row in issues if row['severity'] == 'error']
    warning_codes = {row['code'] for row in issues if row['severity'] == 'warning'}
    caps = {
        'over_budget': ('budget_score', 35), 'missing_accommodation_cost': ('budget_score', 35),
        'missing_food_cost': ('budget_score', 45), 'time_conflict': ('time_score', 35),
        'day_hours': ('time_score', 45), 'opening_time_violation': ('time_score', 30),
        'day_count': ('time_score', 40), 'duplicate_visit': ('route_score', 40),
        'route_optimization_infeasible': ('route_score', 40),
        'missing_attraction': ('information_score', 20), 'destination_mismatch': ('requirement_score', 25),
        'travel_event_conflict': ('route_score', 20), 'weather_risk_conflict': ('route_score', 20),
    }
    scores = {key: int(assessment.get(key, 85)) for key in (
        'requirement_score', 'budget_score', 'time_score', 'route_score', 'information_score')}
    for issue_row in issues:
        cap = caps.get(issue_row['code'])
        if cap:
            key, maximum = cap
            scores[key] = min(scores[key], maximum)
    overall = round(scores['requirement_score']*.25 + scores['budget_score']*.20 +
                    scores['time_score']*.20 + scores['route_score']*.20 +
                    scores['information_score']*.15)
    retry_agents = sorted({node for row in errors for node in row['nodes']})
    llm_suggestions = list(suggestions or [])
    if not llm_suggestions and errors:
        llm_suggestions = [f"修复“{row['message']}”；重新运行：{'、'.join(row['nodes'])}。" for row in errors[:8]]
    if warning_codes and not llm_suggestions:
        llm_suggestions = ['保留不确定信息的来源与估算标记，并在出行前核实相关项目。']
    current = {
        'issues': issues, 'overall_score': overall, **scores,
        'problems': [row['message'] for row in issues],
        'suggestions': llm_suggestions[:20], 'passed': not errors,
        'retry_agents': retry_agents,
    }
    validated = ReviewResult.model_validate(current).model_dump(mode='json')
    history = list(state.get('review_history', []))
    history.append({'revision': state.get('revision', 0), 'overall_score': validated['overall_score'],
                    'passed': validated['passed'], 'problems': validated['problems'],
                    'retry_agents': validated['retry_agents']})
    return {'review': validated, 'review_history': history[-10:]}
