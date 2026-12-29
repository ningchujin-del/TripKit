"""由模型拟定行程，程序负责排程和校验。"""
import logging
from datetime import timedelta
from itertools import combinations, pairwise, permutations
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from app.core.agent_policy import route_policy
from app.agents.services.itinerary_rules import opening_windows, open_on_weekday
from app.agents.contract import Agent, AgentExecutionError
from app.agents.schemas.destination import DestinationResearchResult
from app.agents.schemas.itinerary import (
    DraftDay, ItineraryActivity, ItineraryDay, ItineraryDraft,
    ItineraryPlanResult, TransportToNext,
)
from app.agents.schemas.travel_requirements import RequirementExtraction
from app.agents.services.travel_windows import intercity_plan, local_window
from app.agents.services.route_policy import city_route_policy
from app.agents.services.reflection import can_recover
from app.agents.services.preference_constraints import excluded_attraction, requires_semantic_review
from app.agents.services.itinerary_rules import (
    day_constraints, planning_area, same_site, site_identity,
)
from app.agents.tools.transport_tools import _haversine

logger = logging.getLogger(__name__)


class ItineraryAgentInput(BaseModel):
    model_config = ConfigDict(extra='forbid')
    travel_requirements: RequirementExtraction
    destination_info: DestinationResearchResult
    user_input: str = Field(default='', max_length=4000)
    existing_itinerary: ItineraryPlanResult | None = None
    replan_days: list[int] = Field(default_factory=list, max_length=14)
    excluded_attraction_ids: list[str] = Field(default_factory=list, max_length=100)
    add_attraction_ids: list[str] = Field(default_factory=list, max_length=12)
    add_attraction_names: list[str] = Field(default_factory=list, max_length=12)
    remove_attraction_ids: list[str] = Field(default_factory=list, max_length=12)
    remove_attraction_names: list[str] = Field(default_factory=list, max_length=12)
    weather_context: dict[str, dict] = Field(default_factory=dict)
    transport_mode: str = Field(default='市内交通（估算）', max_length=80)
    transfer_minutes: int = Field(default=30, ge=5)
    unavailable_by_date: dict[str, list[str]] = Field(default_factory=dict)
    weather_advice: dict = Field(default_factory=dict)
    intercity_plan: dict = Field(default_factory=dict)
    review_feedback: list[dict] = Field(default_factory=list, max_length=30)
    reserved_cost_per_person: float = Field(default=0, ge=0)
    food_context: dict = Field(default_factory=dict)
    route_observations: list[dict] = Field(default_factory=list, max_length=100)


class ItineraryScheduler(Agent[ItineraryAgentInput, ItineraryPlanResult]):
    name = 'Itinerary'
    responsibility = '将已核验的景点、日期、天气与用户偏好编排为可执行的多日行程。'
    input_schema = ItineraryAgentInput
    output_schema = ItineraryPlanResult
    prompt_file = 'itinerary_planning.txt'

    def __init__(self, llm, *, max_replans: int = 5, on_progress=None, verify_routes=None):
        super().__init__(llm)
        self.max_replans = max(0, min(10, max_replans))
        self.on_progress = on_progress
        self.verify_routes = verify_routes

    async def execute(self, payload: dict) -> ItineraryPlanResult:
        try:
            request = self.input_schema.model_validate(payload)
            req = request.travel_requirements
            if not request.intercity_plan:
                request.intercity_plan = intercity_plan(req.model_dump(mode='json'))
            if not req.destination or not req.travel_date or not req.travel_days:
                raise AgentExecutionError(self.name, '缺少目的地、日期或旅行天数，无法规划行程')
            if request.destination_info.status == 'unavailable' or not request.destination_info.attractions:
                raise AgentExecutionError(self.name, '没有可用的 Destination Agent 景点资料，无法规划行程')

            existing = request.existing_itinerary
            preference_text = '。'.join([*req.special_requirements, request.user_input])
            candidates = {row.attraction_id: row for row in request.destination_info.attractions
                          if not excluded_attraction(row.model_dump(), preference_text)}
            add_ids = self._resolve_ids(request.add_attraction_ids, request.add_attraction_names, candidates)
            remove_ids = self._resolve_existing_ids(
                request.remove_attraction_ids, request.remove_attraction_names, existing)
            existing_ids = {item.attraction_id for day in existing.days for item in day.activities
                            if item.attraction_id} if existing else set()
            excluded_ids = set(request.excluded_attraction_ids)
            if excluded_ids - existing_ids:
                raise AgentExecutionError(self.name, '本次排除景点不属于当前攻略，请重新载入最新攻略后重试。',
                                          code='replacement_scope_invalid')
            # 用户明确要求添加且仍有效的已核验景点优先于本次调整的排除名单。
            excluded_ids.difference_update(add_ids)
            request = request.model_copy(update={'excluded_attraction_ids': sorted(excluded_ids)})
            if set(add_ids).intersection(remove_ids):
                raise AgentExecutionError(self.name, '同一景点不能同时要求保留和移除，请澄清本次修改。',
                                          code='attraction_change_conflict')
            remove_ids = list(dict.fromkeys([*remove_ids, *excluded_ids]))
            candidates = {ident: row for ident, row in candidates.items() if ident not in excluded_ids}
            if not candidates:
                raise AgentExecutionError(self.name,
                    '替换原景点后没有剩余的已核验候选，未重复生成原行程。',
                    code='replacement_candidates_missing')
            if add_ids and existing and not request.replan_days:
                raise AgentExecutionError(self.name, '添加景点时请指定需要调整的日期，以便保留其他日期安排')
            targets = self._target_days(request, add_ids, remove_ids)
            if any(day < 1 or day > req.travel_days for day in targets):
                raise AgentExecutionError(self.name, '重新规划的日期超出本次行程范围')

            locked_days = {}
            if existing:
                locked_days = {day.day: day for day in existing.days if day.day not in targets}
                for day_no, day in list(locked_days.items()):
                    if any(item.attraction_id in remove_ids for item in day.activities):
                        raise AgentExecutionError(self.name, '删除景点与需保留的日期冲突，请把该日期加入 replan_days')

            feedback, history, previous_draft = [], [], None
            # 按实际日期、闭园情况、出行时间窗和已锁定日期判断可行性，目录数量只能作为参考。
            coverage = self._coverage_draft(request, targets, candidates, add_ids, remove_ids, locked_days)
            if not locked_days and not any(day.attraction_ids for day in coverage.days):
                budget = req.per_person_budget
                cheapest = sorted(row.ticket_price or 0 for row in candidates.values() if row.is_main_candidate)
                if budget is not None and cheapest and min(cheapest) + request.reserved_cost_per_person > budget:
                    raise AgentExecutionError(self.name, '已核验景点在当前预算下均无法安排，请调整预算。', code='constraints_infeasible')
            for revision in range(self.max_replans+1):
                try:
                    draft = await self.llm.structured(
                        self.name, self.prompt(), self._model_context(request, targets, add_ids, remove_ids,
                            locked_days, feedback, revision, previous_draft, coverage, history), ItineraryDraft,
                    )
                    if isinstance(draft, dict) and isinstance(draft.get('days'), list):
                        # 每日标题从已核验的景点生成，保留旧模型返回标题时的兼容处理。
                        draft = {**draft, 'days': [{key: value for key, value in day.items() if key != 'title'}
                                                  if isinstance(day, dict) else day for day in draft['days']]}
                    draft = draft if isinstance(draft, ItineraryDraft) else ItineraryDraft.model_validate(draft)
                except Exception as error:
                    if not can_recover('itinerary', error):
                        raise
                    fallback = await self._verified_fallback(request, coverage, targets, locked_days, candidates,
                        add_ids, remove_ids, revision, history)
                    if fallback is not None:
                        await self._progress(revision, 'program_repaired', [], '')
                        return fallback
                    if not isinstance(error, ValidationError) and getattr(error, 'code', None) not in (
                            'model_output_invalid', 'model_output_truncated'):
                        raise
                    feedback = ['行程草案缺少有效日期或景点分配，请按已核验候选重新提供每日安排。']
                    history.append({'attempt': revision+1, 'method': 'model_replan', 'issues': feedback})
                    if revision < self.max_replans:
                        await self._progress(revision, 'model_replan', feedback, '正在重排每日主景点。')
                    continue
                issues = self._validate_draft(draft, targets, candidates, add_ids, remove_ids, locked_days, request)
                if not issues:
                    try:
                        result = await self._build_verified_result(request, draft, targets, locked_days, candidates,
                                                                  add_ids, remove_ids, revision)
                        return result.model_copy(update={'repair_history': history[-11:]})
                    except ValueError as error:
                        issues = [str(error)]
                        history.append({'attempt': revision+1, 'method': 'route_rejected',
                            'days': draft.model_dump(mode='json')['days'], 'issues': issues})
                # 再次调用模型前先尝试修复景点分配。
                # 所有方案都通过同一套硬性校验。
                repaired_issues = []
                # 新的路段测量会立即使旧候选组合失效。
                # 局部替换次数单独计数。
                for local_attempt in range(6):
                    coverage = self._coverage_draft(request, targets, candidates, add_ids, remove_ids, locked_days)
                    repaired = self._repair_draft(draft, coverage, request, candidates, add_ids, remove_ids, locked_days)
                    repaired_issues = self._validate_draft(repaired, targets, candidates, add_ids, remove_ids, locked_days, request)
                    if repaired_issues:
                        break
                    try:
                        result = await self._build_verified_result(request, repaired, targets, locked_days, candidates,
                                                                  add_ids, remove_ids, revision)
                        history.append({'attempt': revision+1, 'method': 'program_repaired', 'issues': issues})
                        await self._progress(revision, 'program_repaired', issues,
                            '已按可用日期校正景点分配并通过时间校验，无需追加模型迭代。')
                        return result.model_copy(update={'planning_method': 'program_repaired', 'repair_history': history[-11:]})
                    except ValueError as error:
                        repaired_issues = [str(error)]
                        history.append({'attempt': revision+1, 'method': 'route_rejected',
                            'days': repaired.model_dump(mode='json')['days'], 'issues': repaired_issues})
                feedback = list(dict.fromkeys([*issues, *repaired_issues]))
                history.append({'attempt': revision+1, 'method': 'model_replan', 'issues': feedback})
                previous_draft = draft
                if revision < self.max_replans:
                    await self._progress(revision, 'model_replan', feedback,
                        f'行程仍有{len(feedback)}项具体约束待修复，进行第{revision+1}/{self.max_replans}次定向重规划。')
            fallback = await self._verified_fallback(request, coverage, targets, locked_days, candidates,
                add_ids, remove_ids, self.max_replans, history)
            if fallback is not None:
                await self._progress(self.max_replans, 'program_repaired', feedback, '')
                return fallback
            raise AgentExecutionError(self.name,
                f'首次编排及{self.max_replans}次重排后仍无法满足行程规则：'+'；'.join(feedback[:3]),
                code='constraints_infeasible')
        except AgentExecutionError:
            raise
        except TimeoutError:
            raise AgentExecutionError(self.name, '行程模型未在剩余预算内返回，已核验路线已保留。',
                                      code='model_timeout') from None
        except Exception as exc:
            logger.warning('Itinerary planning failed: error_type=%s', type(exc).__name__, exc_info=True)
            if getattr(exc, 'code', None):
                raise AgentExecutionError(self.name, str(exc), code=exc.code,
                                          retry_exhausted=getattr(exc, 'retry_exhausted', False)) from exc
            raise AgentExecutionError(self.name, '行程规划失败，请检查需求和景点资料后重试', code=type(exc).__name__) from exc

    async def _verified_fallback(self, request, coverage, targets, locked_days, candidates, add_ids, remove_ids, revision, history):
        if requires_semantic_review('。'.join([
                *request.travel_requirements.special_requirements, request.user_input])):
            return None
        for _ in range(6):
            coverage = self._coverage_draft(request, targets, candidates, add_ids, remove_ids, locked_days)
            coverage = self._repair_draft(coverage, coverage, request, candidates, add_ids, remove_ids, locked_days)
            if self._validate_draft(coverage, targets, candidates, add_ids, remove_ids, locked_days, request):
                return None
            try:
                result = await self._build_verified_result(request, coverage, targets, locked_days, candidates, add_ids, remove_ids, revision)
            except ValueError as error:
                history.append({'attempt': revision+1, 'method': 'route_rejected',
                                'days': coverage.model_dump(mode='json')['days'], 'issues': [str(error)]})
                continue
            return result.model_copy(update={'planning_method': 'program_repaired',
                'repair_history': [*history, {'attempt': revision+1, 'method': 'verified_coverage',
                    'issues': [], 'checks': ['date_coverage', 'opening_hours', 'budget', 'required_attractions', 'weather_constraints']}][-11:]})
        return None

    async def _progress(self, revision, method, issues, message):
        if self.on_progress:
            await self.on_progress({'attempt': revision+1, 'max_replans': self.max_replans,
                                    'method': method, 'issues': issues, 'message': message})

    def _coverage_draft(self, request, targets, candidates, add_ids, remove_ids, locked_days):
        req = request.travel_requirements
        areas = self._areas(request, candidates)
        sites = self._sites(request, candidates)
        locked = {item.attraction_id for day in locked_days.values() for item in day.activities if item.attraction_id}
        locked_areas = [areas[item.attraction_id] for day in locked_days.values() for item in day.activities
                        if not item.is_optional and areas.get(item.attraction_id)]
        eligible = [ident for ident, row in candidates.items()
                    if row.is_main_candidate and ident not in locked and ident not in remove_ids
                    and (req.travel_days == 1 or areas[ident])
                    and not (areas[ident] and any(areas[ident].overlaps(other) for other in locked_areas))]
        budget = req.per_person_budget if req.per_person_budget is not None else float('inf')
        locked_cost = request.reserved_cost_per_person + sum(candidates[ident].ticket_price or 0 for ident in locked if ident in candidates)
        required = set(add_ids) - locked
        required_cost = locked_cost + sum(candidates[ident].ticket_price or 0 for ident in required)
        if required_cost > budget:
            raise AgentExecutionError(self.name, '已保留景点和指定景点的已知门票超出预算，请调整预算。', code='constraints_infeasible')
        options = {}
        policy = route_policy.get()
        for day in targets:
            stamp = req.travel_date + timedelta(days=day-1)
            def verified(order):
                return all((observed := self._route_observation(candidates[left], candidates[right], request, stamp))
                           and observed['minutes'] <= policy.max_transit_minutes for left, right in pairwise(order))

            closed = set(request.unavailable_by_date.get(stamp.isoformat(), []))
            available = [ident for ident in eligible if ident not in closed]
            pairs = []
            rejected = []
            for group in combinations(available, policy.min_main_stops):
                if any(same_site(sites[left], sites[right]) for left, right in combinations(group, 2)):
                    continue
                cost = sum(candidates[ident].ticket_price or 0 for ident in group)
                if locked_cost + cost > budget:
                    continue
                pair_areas = tuple(area for ident in group if (area := areas[ident]))
                same_area = len(pair_areas) == len(group) and all(
                    left.overlaps(right) for left, right in combinations(pair_areas, 2))
                for order in sorted(permutations(group), key=lambda order: not verified(order)):
                    try:
                        self._build_day(day, stamp, [candidates[ident] for ident in order], request)
                    except ValueError as error:
                        if len(rejected) < 3:
                            rejected.append(str(error))
                        continue
                    pairs.append((order, pair_areas, cost, same_area))
            options[day] = sorted(pairs, key=lambda row: (-len(required.intersection(row[0])), not verified(row[0]), not row[3],
                                  sum(self._transfer_minutes(candidates[left], candidates[right], request, stamp)
                                      for left, right in pairwise(row[0])), row[2],
                                  -sum(candidates[ident].recommendation_score for ident in row[0])))
            if not options[day] and rejected:
                raise AgentExecutionError(self.name,
                    f'第{day}天缺少满足交通、开放时间和出行窗口的景点组合：'+'；'.join(rejected),
                    code='constraints_infeasible')

        order = sorted(targets, key=lambda day: len(options[day]))
        assignment = {}
        attempts = 0

        def assign(index, used, used_areas, cost):
            nonlocal attempts
            if index == len(order):
                return required.issubset(used)
            day = order[index]
            for pair, pair_areas, price, _ in options[day]:
                attempts += 1
                if attempts > 12000:
                    return False
                if (used.intersection(pair) or cost + price > budget
                        or any(area.overlaps(previous) for area in pair_areas for previous in used_areas)):
                    continue
                assignment[day] = list(pair)
                if assign(index+1, used.union(pair), used_areas + pair_areas, cost + price):
                    return True
                del assignment[day]
            return False

        assign(0, locked, tuple(locked_areas), locked_cost)
        return ItineraryDraft(days=[DraftDay(day=day, attraction_ids=assignment.get(day, [])) for day in targets])

    def _repair_draft(self, draft, coverage, request, candidates, add_ids, remove_ids, locked_days):
        proposal = coverage.model_copy(deep=True)
        # 若当日安排在计入最新实测路段耗时后仍与其他日期兼容，则保留模型给出的选点。
        for day in draft.days:
            trial = proposal.model_copy(deep=True)
            trial.days = [day.model_copy(deep=True) if row.day == day.day else row for row in trial.days]
            targets = [row.day for row in trial.days]
            if self._validate_draft(trial, targets, candidates, add_ids, remove_ids, locked_days, request):
                continue
            try:
                self._build_result(request, trial, targets, locked_days, candidates, add_ids, remove_ids, 0)
            except ValueError:
                continue
            proposal = trial
        by_day = {row.day: row for row in proposal.days}
        used = {ident for row in proposal.days for ident in row.attraction_ids}
        used.update(item.attraction_id for day in locked_days.values() for item in day.activities if item.attraction_id)
        areas = self._areas(request, candidates)
        sites = self._sites(request, candidates)
        eligible = {ident for ident, row in candidates.items() if row.is_main_candidate}
        choices = [(None, ident, ident not in eligible) for ident in add_ids]
        choices.extend((row.day, ident, False) for row in draft.days for ident in row.attraction_ids)
        choices.extend((row.day, ident, True) for row in draft.days for ident in row.optional_attraction_ids)
        choices.extend((None, ident, False) for ident in candidates if ident in eligible)
        for preferred_day, ident, optional in choices:
            if ident in used or ident not in candidates or ident in remove_ids:
                continue
            for day_no in sorted(by_day, key=lambda day: (day != preferred_day, len(by_day[day].attraction_ids), day)):
                row = by_day[day_no]
                stamp = request.travel_requirements.travel_date+timedelta(days=day_no-1)
                if ident in request.unavailable_by_date.get(stamp.isoformat(), []):
                    continue
                if len(row.attraction_ids) + len(row.optional_attraction_ids) >= self._daily_limit(request.travel_requirements):
                    continue
                area = areas[ident]
                same_area = area and any(areas[main] and area.overlaps(areas[main]) for main in row.attraction_ids)
                if optional and not same_area:
                    continue
                if not optional and (ident not in eligible or len(row.attraction_ids) >= route_policy.get().target_main_stops
                                     or (request.travel_requirements.travel_days > 1 and not area)
                                     or any(same_site(sites[ident], sites[main]) for main in row.attraction_ids)):
                    continue
                if not optional and area and row.attraction_ids and not same_area and ident not in add_ids:
                    continue
                other_main = [main for other in proposal.days if other.day != day_no for main in other.attraction_ids]
                other_main.extend(item.attraction_id for day in locked_days.values() for item in day.activities
                                  if item.attraction_id and not item.is_optional)
                if not optional and area and any(areas.get(main) and area.overlaps(areas[main]) for main in other_main):
                    continue
                placed = None
                for position in range(len(row.attraction_ids)+1) if not optional else (len(row.attraction_ids),):
                    order = [*row.attraction_ids[:position], ident, *row.attraction_ids[position:], *row.optional_attraction_ids]
                    try:
                        self._build_day(day_no, stamp, [candidates[i] for i in order], request)
                        placed = order[:len(row.attraction_ids)+1]
                        break
                    except ValueError:
                        continue
                if placed is None:
                    continue
                known_cost = request.reserved_cost_per_person + sum(candidates[i].ticket_price or 0 for i in used | {ident} if i in candidates)
                if request.travel_requirements.per_person_budget is not None and known_cost > request.travel_requirements.per_person_budget:
                    continue
                if optional:
                    row.optional_attraction_ids.append(ident)
                else:
                    row.attraction_ids = placed
                used.add(ident)
                break
        return proposal

    @staticmethod
    def _resolve_ids(ids, names, candidates):
        resolved = []
        by_name = {}
        for ident, row in candidates.items():
            by_name.setdefault(row.attraction_name, []).append(ident)
        for ident in ids:
            if ident not in candidates:
                raise AgentExecutionError('Itinerary', '指定的景点编号不属于本次已核验景点')
            resolved.append(ident)
        for name in names:
            matches = by_name.get(name.strip(), [])
            if len(matches) != 1:
                raise AgentExecutionError('Itinerary', '指定景点名称不存在或有重名，请使用景点编号确认')
            resolved.append(matches[0])
        return list(dict.fromkeys(resolved))

    @staticmethod
    def _resolve_existing_ids(ids, names, existing):
        if not ids and not names:
            return []
        if existing is None:
            raise AgentExecutionError('Itinerary', '没有当前攻略可供移除景点，请重新描述要调整的景点。', code='replacement_scope_invalid')
        existing_items = [item for day in existing.days for item in day.activities if item.attraction_id]
        existing_ids = {item.attraction_id for item in existing_items}
        resolved = []
        for ident in ids:
            if ident not in existing_ids:
                raise AgentExecutionError('Itinerary', '指定移除的景点编号不属于当前攻略', code='replacement_scope_invalid')
            resolved.append(ident)
        for name in names:
            matches = [item.attraction_id for item in existing_items
                       if item.activity_name.strip() == name.strip()]
            matches = list(dict.fromkeys(matches))
            if not matches:
                raise AgentExecutionError('Itinerary', '当前攻略中没有找到“'+name+'”，请核对景点名称后重试', code='replacement_scope_invalid')
            if len(matches) > 1:
                raise AgentExecutionError('Itinerary', '“'+name+'”在当前攻略中存在多个编号，请指定景点日期', code='replacement_scope_invalid')
            resolved.append(matches[0])
        return list(dict.fromkeys(resolved))

    @staticmethod
    def _target_days(request, add_ids, remove_ids):
        days = list(dict.fromkeys(request.replan_days))
        existing = request.existing_itinerary
        if existing and remove_ids:
            days.extend(day.day for day in existing.days
                        if any(item.attraction_id in remove_ids for item in day.activities))
        if days:
            return sorted(set(days))
        return list(range(1, request.travel_requirements.travel_days+1))

    def _model_context(self, request, targets, add_ids, remove_ids, locked_days, feedback, revision,
                       previous_draft=None, coverage=None, history=None):
        req = request.travel_requirements.model_dump(mode='json')
        attractions = [row.model_dump(mode='json') for row in request.destination_info.attractions]
        per_person, travelers = req['per_person_budget'] or 0, req['traveler_count'] or 1
        return {
            'route_policy': city_route_policy(req['destination']),
            'travel_requirements': req,
            'requirements': {'destination': req['destination'], 'departure': req['travel_date'],
                'days': req['travel_days'], 'people': req['traveler_count'], 'budget': per_person,
                'pace': req.get('travel_style') or '', 'interests': req['interests'],
                'notes': ' '.join(req['special_requirements'])},
            'fixed_constraints': {'nights': max(0, req['travel_days']-1), 'per_person_budget_cny': per_person,
                'total_budget_cny': req['total_budget'] or per_person*travelers, 'currency': 'CNY'},
            'user_input': request.user_input,
            'destination_attractions': attractions,
            'weather_by_date': request.weather_context,
            'weather_advice': request.weather_advice,
            'unavailable_by_date': request.unavailable_by_date,
            'locked_days': {str(day): value.model_dump(mode='json') for day, value in locked_days.items()},
            'days_to_plan': targets,
            'must_include_attraction_ids': add_ids,
            'must_remove_attraction_ids': remove_ids,
            'excluded_attraction_ids': request.excluded_attraction_ids,
            'transport_mode': request.transport_mode,
            'estimated_transfer_minutes': request.transfer_minutes,
            'route_observations': request.route_observations,
            'transfer_buffer_minutes': route_policy.get().transfer_buffer_minutes,
            'reserved_cost_per_person': request.reserved_cost_per_person,
            'food_plan': request.food_context,
            'validation_feedback': feedback,
            'previous_draft': previous_draft.model_dump(mode='json') if previous_draft else None,
            'rejected_combinations': [row for row in [
                *(request.existing_itinerary.repair_history if request.existing_itinerary else []), *(history or [])]
                if row.get('method') == 'route_rejected'][-8:],
            'feasible_coverage_seed': coverage.model_dump(mode='json') if coverage else None,
            'review_feedback': request.review_feedback,
            'intercity_plan': request.intercity_plan,
            'local_time_windows': {str(day): list(local_window(request.intercity_plan, day,
                request.travel_requirements.travel_days)) for day in targets},
            'revision': revision,
        }

    def _validate_draft(self, draft, targets, candidates, add_ids, remove_ids, locked_days, request):
        issues = []
        if sorted(day.day for day in draft.days) != sorted(targets):
            issues.append(f'本轮必须且只能提供待规划日期：{targets}')
        max_attractions = self._daily_limit(request.travel_requirements)
        used = []
        areas = self._areas(request, candidates)
        eligible = {ident for ident, row in candidates.items() if row.is_main_candidate}
        planned = [(day.day, day.attraction_ids, day.optional_attraction_ids) for day in draft.days]
        planned.extend((day.day,
                        [item.attraction_id for item in day.activities if item.attraction_id and not item.is_optional],
                        [item.attraction_id for item in day.activities if item.attraction_id and item.is_optional])
                       for day in locked_days.values())
        issues.extend(message for _, _, message in day_constraints(
            planned, areas, eligible, request.travel_requirements.travel_days, self._sites(request, candidates)))
        for day in draft.days:
            ids = [*day.attraction_ids, *day.optional_attraction_ids]
            stamp = (request.travel_requirements.travel_date + timedelta(days=day.day-1)).isoformat()
            if set(ids) & set(request.unavailable_by_date.get(stamp, [])):
                issues.append(f'第{day.day}天仍包含因可靠公告或已核实天气风险不宜安排的景点')
            if len(ids) > max_attractions:
                issues.append(f'第{day.day}天景点数量超过当前出行模式上限{max_attractions}')
            if len(set(ids)) != len(ids):
                issues.append(f'第{day.day}天有重复景点')
            for ident in ids:
                if ident not in candidates:
                    issues.append(f'景点编号 {ident} 不在 Destination Agent 已验证结果内')
                if ident in remove_ids:
                    issues.append(f'已要求删除的景点 {ident} 仍出现在行程中')
                if ident in request.excluded_attraction_ids:
                    issues.append(f'本次调整已排除景点 {ident} 仍出现在行程中')
            used.extend(ids)
        if len(set(used)) != len(used):
            issues.append('同一景点不能被重复安排到多个日期')
        if any(ident not in used for ident in add_ids):
            issues.append('本轮行程遗漏了用户指定新增景点')
        if any(ident in used for ident in remove_ids):
            issues.append('本轮行程仍包含用户指定删除景点')

        all_ids = list(used)
        if request.existing_itinerary:
            all_ids.extend(item.attraction_id for day in locked_days.values() for item in day.activities
                           if item.attraction_id)
        if not all_ids:
            issues.append('整次旅行至少需要一个已核验景点，不能返回空攻略')
        if len(set(all_ids)) != len(all_ids):
            issues.append('重排日期不能重复安排已保留日期中的景点')
        if set(all_ids).intersection(request.excluded_attraction_ids):
            issues.append('本次调整排除的旧景点仍出现在最终行程中')
        known_ticket_total = sum(candidates[ident].ticket_price or 0 for ident in set(all_ids)
                                 if ident in candidates and candidates[ident].ticket_price is not None)
        budget = request.travel_requirements.per_person_budget
        if budget is None and request.travel_requirements.total_budget and request.travel_requirements.traveler_count:
            budget = request.travel_requirements.total_budget/request.travel_requirements.traveler_count
        if budget is not None and known_ticket_total + request.reserved_cost_per_person > budget:
            issues.append(f'已知门票 ¥{known_ticket_total:.2f} 加住宿餐饮交通预留 ¥{request.reserved_cost_per_person:.2f} 超过人均预算 ¥{budget:.2f}，请调整景点组合')
        return issues

    @staticmethod
    def _areas(request, candidates):
        return {ident: planning_area(row.location.model_dump(), request.travel_requirements.destination)
                for ident, row in candidates.items()}

    @staticmethod
    def _sites(request, candidates):
        return {ident: site_identity(request.travel_requirements.destination, row.attraction_name, row.poi_id)
                for ident, row in candidates.items()}

    @staticmethod
    def _route_observation(left, right, request, day_date):
        for route in reversed(request.route_observations):
            if (route['origin'] == left.attraction_name and route['destination'] == right.attraction_name
                    and route.get('date') in (None, str(day_date)) and route.get('minutes') is not None):
                return route
        return None

    @staticmethod
    def _transfer_minutes(left, right, request, day_date=None):
        route = ItineraryScheduler._route_observation(left, right, request, day_date)
        if route:
            return route['minutes']
        coords = [(row.location.longitude, row.location.latitude) for row in (left, right)]
        if all(value is not None for point in coords for value in point):
            return max(1, round(_haversine(*coords) * route_policy.get().screening_detour_factor / route_policy.get().screening_speed_kmh * 60))
        return request.transfer_minutes

    @staticmethod
    def _daily_limit(requirements):
        text = ' '.join([requirements.travel_style or '', *requirements.special_requirements,
                         *requirements.traveler_age_groups])
        if requirements.physical_intensity == 'low' or any(word in text for word in ('老人', '长者', '行动不便', '低体力', '婴幼儿')):
            return 3
        if requirements.physical_intensity == 'high' or any(word in text for word in ('特种兵', '紧凑', '高强度')):
            return 5
        if any(word in text for word in ('休闲', '慢游', '悠闲')):
            return 3
        if any(word in text for word in ('深度游', '深度')):
            return 4
        return 3

    async def _build_verified_result(self, request, draft, targets, locked_days, candidates, add_ids, remove_ids, revisions):
        provisional = self._build_result(request, draft, targets, locked_days, candidates, add_ids, remove_ids, revisions)
        if self.verify_routes is None:
            return provisional
        measurements = await self.verify_routes(provisional, candidates)
        keys = {(row['origin'], row['destination'], row.get('date')) for row in measurements}
        request.route_observations = ([row for row in request.route_observations
            if (row['origin'], row['destination'], row.get('date')) not in keys] + measurements)[-100:]
        return self._build_result(request, draft, targets, locked_days, candidates, add_ids, remove_ids, revisions)

    def _build_result(self, request, draft, targets, locked_days, candidates, add_ids, remove_ids, revisions):
        req = request.travel_requirements
        final_days = dict(locked_days)
        known_cost = sum(day.estimated_known_cost for day in locked_days.values())
        for planned_day in draft.days:
            day_date = req.travel_date + timedelta(days=planned_day.day-1)
            attractions = [candidates[ident] for ident in [*planned_day.attraction_ids, *planned_day.optional_attraction_ids]
                           if ident not in remove_ids]
            final = self._build_day(planned_day.day, day_date, attractions, request)
            for activity in final.activities:
                activity.is_optional = activity.attraction_id in planned_day.optional_attraction_ids
            final_days[planned_day.day] = final
            known_cost += final.estimated_known_cost

        final_attraction_ids = {item.attraction_id for day in final_days.values()
                                for item in day.activities if item.attraction_id}
        if final_attraction_ids.intersection(request.excluded_attraction_ids):
            raise ValueError('最终行程仍包含本次调整排除的旧景点')

        result = ItineraryPlanResult(
            destination=req.destination,
            start_date=req.travel_date,
            travel_days=req.travel_days,
            days=[final_days[index] for index in range(1, req.travel_days+1)],
            estimated_known_cost=round(known_cost, 2),
            cost_note='只汇总已知门票金额；餐饮、交通及未知票价未当作零费用，完整预算由 Budget Agent 另行核算。',
            replanned_days=targets,
            preserved_days=sorted(locked_days),
            revisions=revisions,
        )
        return result

    def _build_day(self, day_no, day_date, attractions, request):
        for attraction in attractions:
            if excluded_attraction(attraction.model_dump(), '。'.join([
                    *request.travel_requirements.special_requirements, request.user_input])):
                raise ValueError(f'第{day_no}天{attraction.attraction_name}与用户排除要求冲突')
            if not self._available_on_date(attraction, day_date):
                raise ValueError(f'{attraction.attraction_name}在{day_date}不在记录的开放日期内')
        req = request.travel_requirements
        weather = request.weather_context.get(day_date.isoformat(), {})
        local_start, local_end = local_window(request.intercity_plan, day_no, req.travel_days)
        inbound = request.intercity_plan.get('required') and day_no == 1
        outbound = request.intercity_plan.get('required') and day_no == req.travel_days
        activities = []
        current = 8*60
        activities.append(self._activity(day_date, current, 45, '早餐/出发准备', 'meal',
            location='出发地或途中（地点待确认）' if inbound else '住宿地附近（未指定餐厅）',
            notes=self._diet_note(req)))
        current += 60
        current = self._minute_schedule(current)
        known_cost = 0.
        continuous = 0
        lunch_done = dinner_done = False
        last_attraction = None
        warnings = []
        lunch_duration = 45 if outbound else 60
        if inbound:
            # 这个时段是行程预留，查询到的铁路时刻单独记录。
            lunch_before_visits = local_start >= 13*60
            arrival_end = max(current+5, local_start-60 if lunch_before_visits else local_start)
            activities.append(self._activity(day_date, current, arrival_end-current,
                '城际去程与抵达缓冲（待确认）', 'transport',
                location=f'{req.departure_city} → {req.destination}', notes=request.intercity_plan['notice']))
            current = arrival_end
            if lunch_before_visits:
                current = self._insert_meal(activities, day_date, arrival_end, arrival_end, '午餐', req)
                lunch_done = True
            current = max(current, local_start)
            warnings.append(request.intercity_plan['notice'])
        if not attractions:
            notice = '本轮可行景点安排不足（受资料、可用日期或出行窗口限制），当日留作休息与自由安排；未推荐额外景点，地点与费用需自行确认。'
            activities.append(self._activity(day_date, current, 120, '休息与自由安排', 'rest',
                location='地点自行安排（未指定）', notes=notice))
            current += 120
            warnings.append(notice)
        limit = self._daily_limit(req)
        if len(attractions) > limit:
            raise ValueError(f'第{day_no}天超过每日景点数量上限{limit}')

        for attraction in attractions:
            duration = attraction.recommended_duration or 90
            duration_source = attraction.recommended_duration_origin
            if duration_source == 'unknown':
                duration_source = 'system_default'
            travel = self._transfer_minutes(last_attraction, attraction, request, day_date) if last_attraction else 0
            if travel is None:
                raise ValueError(f'第{day_no}天存在公共交通耗时待核实的路段，请换用可核实的候选。')
            measured_route = self._route_observation(last_attraction, attraction, request, day_date) if last_attraction else None
            if measured_route and travel > route_policy.get().max_transit_minutes:
                raise ValueError(f'第{day_no}天{last_attraction.attraction_name} → {attraction.attraction_name}'
                                 f'公共交通{travel}分钟，超过{route_policy.get().max_transit_minutes}分钟，请替换候选。')
            transfer = travel + route_policy.get().transfer_buffer_minutes if last_attraction else 0
            projected_end = current + transfer + duration
            lunch_due = current >= 11*60+30 or projected_end > 12*60+30
            lunch_after_stop = outbound and current < 12*60 and projected_end + lunch_duration <= local_end
            if not lunch_done and lunch_due and not lunch_after_stop:
                current = self._insert_meal(activities, day_date, current, 12*60, '午餐', req, duration=lunch_duration)
                lunch_done, continuous = True, 0
            if not dinner_done and (current >= 17*60+30 or projected_end > 18*60+30):
                current = self._insert_meal(activities, day_date, current, 18*60, '晚餐', req)
                dinner_done, continuous = True, 0
            if continuous >= 180:
                activities.append(self._activity(day_date, current, 30, '休息/补水', 'rest',
                    location='景点周边', notes='系统安排的体力恢复时间。'))
                current += 30
                continuous = 0
            arrival = current + transfer
            start = self._fit_opening_hours(arrival, duration, attraction)
            if start > arrival:
                wait = start-arrival
                if wait >= 10:
                    activities.append(self._activity(day_date, arrival, wait, '等待景点开放', 'rest',
                        location=attraction.location.address or '景点入口附近',
                        notes='按已记录开放时间安排的等候时间。'))
            end = start + duration
            if end > local_end:
                raise ValueError(f'第{day_no}天景点 {attraction.attraction_name} 无法在抵达/返程窗口内完成，请换一天安排')
            if end > 21*60:
                raise ValueError(f'第{day_no}天景点 {attraction.attraction_name} 无法在 21:00 前完成')
            note_parts = []
            if attraction.opening_hours_status == 'unknown' or not attraction.opening_hours:
                note_parts.append('营业时间未知，出行前需核实。')
                warnings.append(f'{attraction.attraction_name}营业时间未知')
            else:
                note_parts.append('资料开放时间：'+attraction.opening_hours+'；请在闭园前结束游览，出行前复核。')
            if attraction.ticket_price is None:
                note_parts.append('门票价格未知，不按免费计入预算。')
            # 根据实际天气描述判断是否下雨，单有雨量字段不足以判断。
            weather_text = ' '.join(str(weather.get(key) or '') for key in
                ('label', 'dayweather', 'nightweather', 'description', 'weather')).lower()
            if any(term in weather_text for term in ('雨', 'rain', 'storm')):
                if attraction.indoor is None:
                    note_parts.append('天气预报提示可能有雨，景点室内外属性未知，请出行前复核。')
                elif not attraction.indoor:
                    note_parts.append('天气预报提示可能有雨，该景点为户外活动，遇雨请调整。')
            activity = self._activity(day_date, start, duration, attraction.attraction_name,
                'attraction', attraction_id=attraction.attraction_id,
                location=attraction.location.address or attraction.location.district or '位置未知',
                description=attraction.description or '景点简介暂无已验证资料。',
                duration_source=duration_source,
                cost=attraction.ticket_price,
                cost_source=attraction.ticket_price_status if attraction.ticket_price is not None else 'unknown',
                source=attraction.source,
                notes=' '.join(note_parts))
            activities.append(activity)
            if last_attraction:
                previous = next(item for item in reversed(activities[:-1]) if item.activity_type == 'attraction')
                previous.transport_to_next = TransportToNext(
                    mode='公共交通', estimated_minutes=travel,
                    source='verified_tool' if measured_route else 'planning_estimate',
                    notes=f'按实测公共交通预留，并增加{route_policy.get().transfer_buffer_minutes}分钟机动。' if measured_route else '交通耗时为规划估算，实际公共交通待核实。')
                if not measured_route:
                    warnings.append(f'{last_attraction.attraction_name} → {attraction.attraction_name}公共交通耗时待核实')
            current = end
            continuous += duration + travel
            known_cost += attraction.ticket_price or 0
            last_attraction = attraction

        if not lunch_done:
            current = self._insert_meal(activities, day_date, current, 12*60, '午餐', req, duration=lunch_duration)
            lunch_done = True
        if not dinner_done:
            if outbound:
                if current > local_end:
                    raise ValueError(f'第{day_no}天用餐与返程预留窗口冲突，请减少活动')
                if current < local_end:
                    activities.append(self._activity(day_date, current, local_end-current,
                        '休息与返程准备', 'rest', location='地点待确认', notes='预留行李整理和前往出发站时间。'))
                return_buffer = request.intercity_plan.get('return_buffer_minutes', 300)
                activities.append(self._activity(day_date, local_end, return_buffer,
                    '城际返程预留（待确认）', 'transport',
                    location=f'{req.destination} → {req.departure_city}', notes=request.intercity_plan['notice']))
                current = local_end+return_buffer
                warnings.append(request.intercity_plan['notice'])
            current = self._insert_meal(activities, day_date, current, 18*60, '晚餐', req)
            if outbound:
                activities[-1].location = '返程途中或抵达后（地点待确认）'
                activities[-1].notes += ' 城际返程日用餐地点随实际车次确定，不指定目的地餐厅。'
        activities.sort(key=lambda item: item.start_time)
        if max(self._to_minutes(item.end_time) for item in activities) > 21*60:
            raise ValueError(f'第{day_no}天安排超过 21:00，需减少景点或缩短游览时间')
        intensity = 'packed' if len(attractions) >= 5 else 'relaxed' if len(attractions) <= 2 else 'balanced'
        return ItineraryDay(day=day_no, date=day_date, intensity=intensity,
            activities=activities, free_day=not attractions, attraction_count=len(attractions),
            estimated_known_cost=round(known_cost, 2), warnings=list(dict.fromkeys(warnings)))

    @staticmethod
    def _diet_note(requirements):
        preference = '饮食偏好：' + '、'.join(requirements.food_preference) + '。' if requirements.food_preference else '按当天游览区域就近用餐。'
        constraints = '忌口与过敏要求：' + '、'.join(requirements.dietary_constraints) + '，点餐前向餐厅确认。' if requirements.dietary_constraints else ''
        return preference + constraints

    def _insert_meal(self, activities, day_date, current, target, name, requirements, *, duration=60):
        start = max(current, target)
        if start > current and start-current >= 20:
            activities.append(self._activity(day_date, current, start-current, '休息/自由活动', 'rest',
                location='地点自行安排', notes='为用餐或下一活动预留缓冲。'))
        activities.append(self._activity(day_date, start, duration, name, 'meal',
            location='用餐地点待确认（未指定餐厅）', notes=self._diet_note(requirements)))
        return start+duration

    @staticmethod
    def _available_on_date(attraction, day_date):
        if attraction.opening_hours_status != 'verified_record':
            return True
        return open_on_weekday(attraction.opening_hours, day_date)

    def _fit_opening_hours(self, start, duration, attraction):
        if attraction.opening_hours_status != 'verified_record' or not attraction.opening_hours:
            return start
        windows = opening_windows(attraction.opening_hours)
        if not windows:
            return start
        for opens, closes in windows:
            candidate = max(start, opens)
            if candidate + duration <= closes:
                return candidate
        raise ValueError(f'{attraction.attraction_name}在记录的开放时间内无法容纳{duration}分钟游览')

    @staticmethod
    def _activity(day_date, start, duration, name, activity_type, *, attraction_id=None,
                  location='', description='', duration_source='system_default', cost=None,
                  cost_source='unknown', source=None, notes=''):
        end = start + duration
        if end > 24*60:
            raise ValueError('活动时间超过当天范围')
        slot = 'morning' if start < 11*60 else 'noon' if start < 14*60 else 'afternoon' if start < 17*60 else 'evening'
        return ItineraryActivity(
            date=day_date, time_slot=slot,
            start_time=f'{start//60:02d}:{start%60:02d}', end_time=f'{end//60:02d}:{end%60:02d}',
            activity_name=name, activity_type=activity_type, attraction_id=attraction_id,
            location=location, description=description, estimated_duration=duration,
            estimated_duration_source=duration_source, estimated_cost=cost,
            estimated_cost_source=cost_source, source=source or [], notes=notes,
        )

    @staticmethod
    def _to_minutes(time_text):
        return int(time_text[:2])*60 + int(time_text[3:])

    @staticmethod
    def _minute_schedule(value):
        return ((value+14)//15)*15
