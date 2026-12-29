"""根据旅行依赖和审核结果调度首次规划与局部返工。"""
from datetime import datetime
from pathlib import Path
import re
from zoneinfo import ZoneInfo

from app.agents.nodes.requirement_node import requirement_analysis
from app.agents.provider import AgentError
from app.agents.routing import REQUIREMENT_IMPACTS, SPECIALISTS, repair_closure
from app.agents.schemas.memory import DynamicChange
from app.agents.services.itinerary_rules import (
    current_itinerary_attractions, match_existing_attraction_names,
    explicitly_requested_days, has_unresolved_partial_scope, requests_existing_attractions_replaced,
)
from app.agents.services.reflection import fingerprint, reflect
from app.agents.state import PlanningTask, TravelRequirements


async def planner(state, runtime):
    from app.agents.nodes.shared import planner_context

    if state.get('monitor_events') and 'task' in state:
        cache_ok = getattr(runtime, 'evidence_reusable', None)
        expired = [name for name in ('accommodation', 'transport', 'route_transport', 'food')
                   if cache_ok and not cache_ok(name, state)]
        if expired:
            return {'monitor_events': False, 'event_replans': 0, 'event_constraints': {},
                    'itinerary_change': {}, 'repair_nodes': ['weather', 'budget', *expired],
                    'decision': 'repair', 'decision_reason': '先复核过期报价与天气，再按公告影响判断是否调整行程。'}
        return {'monitor_events': False, 'event_replans': 0, 'event_constraints': {}, 'decision': 'monitor',
                'decision_reason': '先更新天气及可信公告，按实际影响决定是否重新规划。'}
    if state.get('user_change') and 'task' in state:
        observation = {
            'user_change': state['user_change'],
            'reference_date': datetime.now(ZoneInfo('Asia/Shanghai')).date().isoformat(),
            'current_requirements': state['requirements'],
            'current_itinerary': {'days': current_itinerary_attractions(state)},
            'current_critic_review': _adjustment_review_view(state.get('review') or {}),
            'previous_adjustments': [{key: row[key] for key in (
                'turn', 'instruction', 'requirements_patch', 'replan_days', 'affected_agents') if key in row}
                for row in (state.get('adjustment_history') or [])[-3:]],
            'current_long_term_preferences': _saved_preferences(state),
            'allowed_requirement_fields': list(TravelRequirements.model_fields),
            'allowed_agents': sorted(SPECIALISTS-{'route_transport'}),
        }
        change_prompt = (Path(__file__).resolve().parents[1] / 'prompts' / 'dynamic_adjustment.txt').read_text(encoding='utf-8')
        change = await runtime.model.structured('Planner', change_prompt, observation, DynamicChange)
        if not isinstance(change, DynamicChange):
            change = DynamicChange.model_validate(change)
        existing_attractions = current_itinerary_attractions(state)
        try:
            named_removals = match_existing_attraction_names(
                change.remove_attraction_names, existing_attractions)
        except ValueError as error:
            raise AgentError(str(error), stage='planner', code='attraction_change_ambiguous') from None
        replace_existing = (change.exclude_existing_attractions
                            or (not named_removals
                                and requests_existing_attractions_replaced(state['user_change'])))
        previous_requirements = TravelRequirements.model_validate(state['requirements']).model_dump(mode='json')
        requirements = dict(previous_requirements)
        allowed = set(TravelRequirements.model_fields)
        if set(change.requirements_patch) - allowed:
            raise AgentError('行程调整包含不支持的需求字段，请重新描述')
        requirements.update(change.requirements_patch)
        requirements = TravelRequirements.model_validate(requirements).model_dump(mode='json')
        if requirements['days'] > getattr(runtime, 'max_travel_days', 14):
            raise AgentError('调整后的天数超过系统允许的最大行程天数')
        # 模型调整的出行范围受已授权目录约束。
        if requirements['destination'] != state['requirements']['destination']:
            raise AgentError('更换目的地请创建新旅行，以重新校验城市权限与景点资料')
        required = set(change.affected_agents)
        changed = {key for key, value in requirements.items() if value != previous_requirements.get(key)}
        for field in changed:
            required.update(REQUIREMENT_IMPACTS.get(field, ()))
        if change.add_attraction_names or replace_existing or named_removals:
            required.add('destination')
        if change.remove_attraction_names or change.replan_days or replace_existing:
            required.add('itinerary')
        selected = repair_closure(required)
        # 保留旧审核记录，为本次编辑重新分配修复次数。
        repair_cycle = state.get('repair_cycle', 0) + 1
        targets = change.replan_days
        if any(day < 1 or day > requirements['days'] for day in targets):
            raise AgentError('指定的调整日期超出行程范围')
        if changed & {'days', 'departure'}:
            targets = []  # 日期或行程天数变更后，原有的日期锁定失效。
        elif change.add_attraction_names and not targets and not replace_existing:
            days = state.get('itinerary', {}).get('days', [])
            targets = [min(days, key=lambda day: (len(day.get('visits', [])), day['day']))['day']] if days else [1]
        if named_removals:
            targets = sorted(set(targets) | {row['day'] for row in named_removals})
        if replace_existing and not targets:
            requested_days = explicitly_requested_days(state['user_change'])
            if requested_days:
                if any(day < 1 or day > requirements['days'] for day in requested_days):
                    raise AgentError('指定的替换日期超出行程范围，请重新确认日期。',
                                     stage='planner', code='replacement_scope_invalid')
                targets = requested_days
            elif has_unresolved_partial_scope(state['user_change']):
                raise AgentError('请明确要替换的行程日期或景点名称，其他日期会保留。',
                                 stage='planner', code='replacement_scope_ambiguous')
            else:
                targets = list(range(1, requirements['days']+1))
        target_days = set(targets)
        excluded_attractions = list(named_removals)
        if replace_existing:
            excluded_attractions.extend(row for row in existing_attractions
                                        if row['day'] in target_days)
        excluded_attraction_ids = list(dict.fromkeys(
            row['attraction_id'] for row in excluded_attractions))
        replaced_attractions = list({(row['day'], row['attraction_id']): row
                                     for row in excluded_attractions}.values())
        history = list(state.get('adjustment_history', []))
        history.append({'instruction': state['user_change'], 'rationale': change.rationale,
                        'affected_agents': selected, 'turn': len(history)+1,
                        'requirements_patch': {key: requirements[key] for key in changed},
                        'replan_days': targets, 'add_attraction_names': change.add_attraction_names,
                        'remove_attraction_names': change.remove_attraction_names, 'repair_cycle': repair_cycle,
                        'excluded_attraction_ids': excluded_attraction_ids,
                        'replaced_attractions': replaced_attractions,
                        'revision': state.get('revision', 0)+1})
        analysis_update = await requirement_analysis({**state, 'requirements': requirements}, runtime)
        return {'requirements': requirements, 'revision': 0, 'repair_cycle': repair_cycle,
                'critic_exhausted': False, 'reflection': {}, 'event_replans': 0,
                'repair_nodes': selected,
                **analysis_update,
                'itinerary_change': {'replan_days': targets,
                    'exclude_existing_attractions': replace_existing,
                    'excluded_attraction_ids': excluded_attraction_ids,
                    'replaced_attractions': replaced_attractions,
                    'add_attraction_names': change.add_attraction_names,
                    'remove_attraction_names': change.remove_attraction_names,
                    'instruction': state['user_change']},
                'user_change': None,
                'adjustment_history': history[-20:],
                'react_observation': observation | {'change_rationale': change.rationale},
                'decision': 'repair', 'decision_reason': change.rationale}
    if 'task' not in state:
        prompt = (Path(__file__).resolve().parents[1]/'prompts'/'planner_dispatch_v1.txt').read_text(encoding='utf-8')
        task = await runtime.model.structured('Planner', prompt, planner_context(state), PlanningTask)
        return {'task': task, 'revision': 0, 'repair_cycle': 0,
                'repair_nodes': repair_closure(['destination', 'weather']),
                'decision': 'plan', 'decision_reason': '按依赖调度专业节点'}
    monitor = state.get('event_monitor') or {}
    if monitor.get('needs_replan'):
        attempts = state.get('event_replans', 0)
        if attempts >= runtime.max_revisions:
            raise AgentError('事件影响经多轮调整仍未解除，未输出受关闭或中断影响的攻略')
        from app.agents.nodes.event_monitor_node import constraints_for_monitor
        constraints = constraints_for_monitor(state, monitor)
        targets = monitor.get('affected_days', [])
        prior_change = state.get('itinerary_change') or {}
        return {'event_replans': attempts+1,
            'repair_nodes': repair_closure(monitor.get('retry_agents', ['itinerary'])),
            'event_constraints': constraints,
            'itinerary_change': {**prior_change, 'replan_days': sorted(set(targets) | set(prior_change.get('replan_days', []))),
                'instruction': '依据已核实公告与天气风险调整受影响日期；遵守 event_constraints 并保留其他日期。'},
            'react_observation': {'verified_event_impacts': monitor.get('impacts', [])},
            'decision': 'repair', 'decision_reason': '旅行事件与原行程冲突，按确定性约束局部重规划。'}
    errors = [row for row in state['review']['issues'] if row['severity'] == 'error']
    if any(row['code'] == 'ai_review_unavailable' for row in errors):
        # 旧检查点可能将服务故障归因于行程节点。
        # 识别这种情况后结束旧循环，避免对相同数据再次返工。
        raise AgentError('审核服务暂未完成，已保留现有规划结果；请重试审核。',
                         stage='reviewer',code='review_service_unavailable',issues=errors)
    if not errors:
        history = _settle_reflections(state, errors)
        return {'decision': 'write', 'decision_reason': '审核通过，交给 Writer 汇总',
            'reflection_history': history}
    remaining = runtime.remaining() if hasattr(runtime, 'remaining') else None
    if remaining is not None and remaining <= runtime.downstream_reserve('itinerary')+5:
        reasons = '；'.join(row['message'] for row in errors[:3])
        raise AgentError('本次执行剩余时间不足以完成修复，仍有约束：'+reasons,
                         stage='reviewer', code='repair_budget_exhausted', issues=errors)
    repair_cycle = state.get('repair_cycle', 0)
    cycle_history = {key: row for key, row in (state.get('reflection_history') or {}).items()
                     if row.get('repair_cycle', 0) == repair_cycle}
    limit_reached = review_repair_budget_exhausted(
        state, errors, runtime, history=cycle_history)
    if limit_reached:
        reasons = '；'.join(row['message'] for row in errors[:3])
        raise AgentError('审核修复预算已用完，仍有约束：'+reasons,
                         stage='reviewer', code='repair_budget_exhausted', issues=errors)
    history = _settle_reflections(state, errors)
    required = {node for row in errors for node in row['nodes']}
    selected = repair_closure(required)
    key, reflection = await reflect(state, runtime, kind='review', nodes=selected, errors=errors,
        attempt=state['revision']+1, history=list(cycle_history.values()))
    prior = [row for row in history.values() if row.get('kind') == 'review'
        and row.get('problem_signature') == reflection['problem_signature']
        and row.get('plan_signature') == reflection['plan_signature']
        and row.get('evidence_signature') == reflection['evidence_signature']
        and row.get('strategy') == reflection['strategy']
        and row.get('corrections') == reflection['corrections']
        and row.get('repair_cycle', 0) == repair_cycle]
    if prior:
        raise AgentError('重复修复后仍未满足行程约束',
                         stage='reviewer', code='review_constraints', issues=errors)
    history[key] = reflection
    targets = review_repair_days(state, errors)
    change = state.get('itinerary_change') or {}
    return {'revision': state['revision']+1, 'repair_nodes': selected,
        'itinerary_change': {**change, 'replan_days': targets},
        'reflection': reflection, 'reflection_history': history,
        'react_observation': {'issues': errors, 'repair_targets': selected},
        'decision': 'repair', 'decision_reason': '正在根据审核意见调整行程（第'+str(state['revision']+1)+'轮）'}


def review_repair_days(state, errors):
    """只有每个硬性问题都能定位到局部范围时，才锁定其他日期。"""
    targets = set()
    for error in errors:
        days = {error['day']} if error.get('day') else set()
        days.update(int(value) for value in re.findall(r'第(\d+)天', error.get('message', '')))
        if not days and error.get('attraction_id'):
            days.update(day['day'] for day in state.get('itinerary', {}).get('days', [])
                        if any(visit['attraction_id'] == error['attraction_id'] for visit in day.get('visits', [])))
        if not days:
            return []
        targets.update(days)
    return sorted(targets)


def review_repair_budget_exhausted(state, errors, runtime, *, history=None):
    cycle = state.get('repair_cycle', 0)
    if history is None:
        history = {key: row for key, row in (state.get('reflection_history') or {}).items()
                   if row.get('repair_cycle', 0) == cycle}
    used = sum(row.get('kind') == 'review' for row in history.values())
    return max(used, state.get('revision', 0)) >= runtime.max_revisions


def _settle_reflections(state, errors):
    current = {row['code'] for row in errors}
    signature = fingerprint(state.get('itinerary', {}).get('days', []))
    history = {}
    repair_cycle = state.get('repair_cycle', 0)
    for key, original in (state.get('reflection_history') or {}).items():
        row = dict(original)
        if (row.get('repair_cycle', 0) == repair_cycle and row.get('kind') == 'review'
                and row.get('outcome') == 'pending'):
            prior = set(row.get('issue_codes', []))
            row.update(resolved=sorted(prior-current), remaining=sorted(prior & current),
                outcome='resolved' if not prior & current else 'no_progress' if row.get('plan_signature') == signature else 'partially_resolved')
        history[key] = row
    return history


def _adjustment_review_view(review):
    issues = review.get('issues', [])
    errors = [row for row in issues if row.get('severity') == 'error']
    warnings = [row for row in issues if row.get('severity') == 'warning'][:5]
    fields = ('code', 'severity', 'message', 'nodes', 'day', 'attraction_id')
    return {'passed': review.get('passed'), 'issues': [
        {key: row[key] for key in fields if key in row} for row in [*errors, *warnings]]}


def _saved_preferences(state):
    memory = state.get('memory_context') or {}
    preferences = memory.get('long_term_preferences') or {}
    return {'explicitly_saved': preferences.get('explicitly_saved', []),
            'explicit_preferences': preferences.get('explicit_preferences', {})}
