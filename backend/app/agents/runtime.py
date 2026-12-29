import asyncio
from time import perf_counter, monotonic
from uuid import uuid4
import httpx
from pydantic import ValidationError
from langgraph.errors import GraphInterrupt
from app.agents.provider import AgentError
from app.agents.contract import AgentExecutionError
from app.agents.services.model_adapter import (StructuredModelAdapter, current_model_calls,
    current_repair_context, current_deadline, current_node_deadline, current_external_reserve,
    current_timings, current_task_memory, record_elapsed)
from app.agents.services.context_compaction import build_handoff, current_context_metrics
from app.agents.services.reflection import can_recover, reflect
from app.core.agent_policy import (
    CostPolicy, ExecutionPolicy, FoodPolicy, RoutePolicy, cost_policy, execution_policy, route_policy,
)
from app.agents.tools.dining_mcp import DiningSearch
from app.agents.tools.tool_registry import ToolRegistry, travel_tool_scope
from app.agents.services.observations import DecisionRecord, evidence_is_current, tool_observations
from app.agents.memory.conversation_memory import task_memory

NODE_LABELS = {'planner': 'Travel Master 主控调度', 'knowledge': 'pgvector 文旅资料检索', 'destination': '景点专家智能体', 'transport': '交通专家智能体',
    'travel_master': 'Travel Master 任务入口', 'clarification': '补充旅游需求',
    'prepare': '校验旅游需求与城市资料', 'approval': '确认已审核攻略',
    'event_monitor': '旅行事件监测智能体', 'weather_refresh': '更新目的地天气',
    'weather': '天气专家智能体', 'accommodation': '住宿专家智能体',
    'requirement': '需求分析智能体', 'food': '美食规划智能体', 'route_optimizer': '路线优化智能体',
    'route_transport': '优化后交通路段刷新',
    'route_transport_initial': '原路线交通矩阵查询',
    'budget': '程序预算核算与优化建议',
    'itinerary': '行程编排智能体', 'reviewer': '旅游攻略 Critic 审核', 'writer': '引用式攻略生成'}

# 为完整运行的下游阶段预留时长，管理员配置的总时长较短时按比例缩放。
_DOWNSTREAM_RESERVE = {
    'travel_master': 65, 'requirement': 65, 'prepare': 65, 'planner': 60,
    'knowledge': 58, 'destination': 50, 'weather': 50, 'transport': 46,
    'accommodation': 46, 'food': 16, 'itinerary': 32,
    'route_transport_initial': 27, 'route_optimizer': 23, 'route_transport': 19,
    'budget': 16, 'event_monitor': 16, 'weather_refresh': 16,
    'reviewer': 11, 'approval': 9, 'writer': 5,
}


class GraphRuntime:
    def __init__(self, model, weather, emit, max_revisions=2, node_timeout=90, mcp=None, retrieve_knowledge=None, event_tool=None,
                 prepare_requirements=None, max_node_retries=2, max_clarifications=3, itinerary_max_replans=2,
                 total_timeout=600, food_policy=None, routing_policy=None, expense_policy=None,
                 execution_limits=None):
        self.model = StructuredModelAdapter.wrap(model)
        self.weather, self.emit = weather, emit
        self.max_revisions, self.node_timeout = max(0, min(12, max_revisions)), node_timeout
        self.total_timeout = min(1800, max(30, total_timeout))
        self.itinerary_max_replans = max(0, min(10, itinerary_max_replans))
        self.mcp = mcp
        self.food_policy = food_policy or FoodPolicy()
        self.routing_policy = routing_policy or RoutePolicy()
        self.expense_policy = expense_policy or CostPolicy()
        self.execution_limits = execution_limits or ExecutionPolicy()
        self.dining = DiningSearch(mcp, self.food_policy) if mcp is not None else None
        from app.agents.nodes.budget_node import LEDGER
        from app.agents.nodes.reviewer_node import AUDIT_ROUTE
        from app.agents.nodes.writer_node import RENDER_GUIDE
        self.tools = ToolRegistry()
        self.tools.register_local('budget', LEDGER)
        self.tools.register_local('reviewer', AUDIT_ROUTE)
        self.tools.register_local('writer', RENDER_GUIDE)
        self.retrieve_knowledge = retrieve_knowledge
        self.supplement_knowledge = None
        self.event_tool = event_tool
        self.prepare_requirements = prepare_requirements
        self.max_node_retries = max(0, min(2, max_node_retries))
        self.max_clarifications = max(1, min(5, max_clarifications))
        self.node_calls = 0
        # 每轮涵盖完整的依赖流程。
        # 两处上限都随配置的审核与事件修复轮数调整。
        repair_rounds = self.max_revisions + self.itinerary_max_replans
        self.max_node_calls = max(120, 24*(repair_rounds+1)*(self.max_node_retries+1))
        self.recursion_limit = 64+40*repair_rounds
        # 审核和修复可复用本次运行的酒店证据，避免对相同日期重复付费查询。
        # 证据不会跨账户共享。
        self.hotel_queries = {}
        self.route_query_scopes = set()
        self.review_assessments = {}
        self.itinerary_observations = {}
        self.deadline_at = None
        self.build_version = __import__('os').getenv('TRIPKIT_BUILD_VERSION', 'workspace')[:80]

    def begin_deadline(self, started_at=None):
        self.deadline_at = (monotonic() if started_at is None else started_at) + self.total_timeout
        current_deadline.set(self.deadline_at)

    def downstream_reserve(self, name):
        return max(5.0, _DOWNSTREAM_RESERVE.get(name, 16) * min(1, self.total_timeout / 180))

    def remaining(self):
        return None if self.deadline_at is None else max(0.0, self.deadline_at - monotonic())

    def metadata(self):
        return {'code_version': self.build_version, 'effective_timeout_seconds': self.total_timeout,
                'max_revisions': self.max_revisions, 'itinerary_max_replans': self.itinerary_max_replans,
                'max_node_retries': self.max_node_retries,
                'no_retry_nodes': ['accommodation', 'event_monitor', 'food', 'itinerary', 'planner', 'route_optimizer',
                                   'route_transport', 'route_transport_initial', 'reviewer', 'transport',
                                   'weather', 'weather_refresh'],
                'writer_max_retries': 1}

    def node(self, name, function):
        async def execute(state):
            revision = state.get('revision', 0)
            state_key = {'requirement': 'requirement_analysis', 'route_optimizer': 'route_optimization',
                         'route_transport_initial': 'transport_plan',
                         'route_transport': 'transport_plan'}.get(name, name)
            repair_name = 'route_transport' if name == 'route_transport_initial' else name
            # 子图中的路段工具按最终方向、日期和报价指纹复用每一条路段。
            check_route_scope = bool(travel_tool_scope.get()) and name in ('route_transport_initial', 'route_transport')
            if (state_key in state and repair_name not in state.get('repair_nodes', [])
                    and not check_route_scope
                    and self.evidence_reusable(name, state)
                    and name not in ('planner', 'knowledge', 'reviewer', 'writer', 'requirement', 'event_monitor',
                                     'weather_refresh', 'food', 'budget')):
                await self.emit('node_cached', {'node': name, 'label': NODE_LABELS[name], 'revision': revision})
                return self.record(name, revision, 'cached', 0, [], decision=self.decide(
                    name, state, {}, 'reuse', '当前修复范围未改变此结果', '继续下游校验'))
            optional = self.optional_result(name, state, self.expense_policy)
            if optional is not None:
                await self.emit('node_skipped', {'node': name, 'label': NODE_LABELS[name], 'revision': revision,
                                               'reason': '按本次任务范围复用预算估算或标记未查询，不调用专业模型/工具。'})
                return {**optional, **self.record(name, revision, 'skipped', 0, [], decision=self.decide(
                    name, state, optional, 'skip', '当前任务选项无需执行此能力', '将未查询状态传递给下游'))}
            payload = {'node': name, 'label': NODE_LABELS[name], 'revision': revision}
            await self.emit('node_start', payload)
            started = perf_counter()
            calls = []
            token = current_model_calls.set(calls)
            context_metrics = []
            context_token = current_context_metrics.set(context_metrics)
            timings = {}
            timing_token = current_timings.set(timings)
            observations = []
            observation_token = tool_observations.set(observations)
            memory_token = current_task_memory.set(task_memory(state, name))
            reserve_token = current_external_reserve.set(self.downstream_reserve(name))
            reflections = {}
            degraded = False
            recovery = state.get('reflection') or {}
            repair_token = current_repair_context.set(recovery if repair_name in recovery.get('nodes', []) else None)
            node_budget = self.timeout_for(name)
            node_deadline = monotonic() + node_budget
            node_deadline_token = current_node_deadline.set(node_deadline)
            routing_token = route_policy.set(self.routing_policy)
            cost_token = cost_policy.set(self.expense_policy)
            execution_token = execution_policy.set(self.execution_limits)
            # 外部 MCP 节点失败后重试会把一次故障放大成整轮超时；这些节点
            # 已有明确降级出口，超时/服务错误直接交给降级结果继续编排。
            no_retry_nodes = {'weather', 'weather_refresh', 'food',
                              'accommodation', 'transport', 'route_transport_initial',
                              'route_transport', 'route_optimizer', 'itinerary',
                              'event_monitor', 'reviewer', 'planner'}
            node_retries = 0 if name in no_retry_nodes else min(
                self.max_node_retries, 1 if name == 'writer' else self.max_node_retries)
            try:
                for attempt in range(node_retries+1):
                    self.node_calls += 1
                    if self.node_calls > self.max_node_calls:
                        raise AgentError('本轮节点执行已达到上限，流程停止以避免循环')
                    attempt_started = perf_counter()
                    try:
                        async with asyncio.timeout(max(0, node_deadline-monotonic())):
                            update = await function(state, self)
                        degraded = degraded or bool(update.get('degraded_fields'))
                        break
                    except (AgentError, AgentExecutionError, ValidationError, TimeoutError, httpx.HTTPError) as error:
                        # 非关键来源使用其节点时长预算，超时时立即降级，避免再发起一次耗时调用。
                        if isinstance(error, TimeoutError):
                            update = self.degraded_update(name, state)
                            if update is not None:
                                degraded = True
                                observations.append({'source': name, 'status': 'unknown', 'code': 'node_timeout'})
                                break
                            raise
                        # 结构化适配器已对校验失败重试一次，并将 Pydantic 字段错误放入修复提示词。
                        if getattr(error, 'retry_exhausted', False) or getattr(error, 'code', None) in (
                                'model_timeout', 'model_unavailable', 'model_rate_limited',
                                'model_output_invalid', 'model_output_truncated'):
                            update = self.degraded_update(name, state)
                            if update is not None:
                                degraded = True
                                break
                            raise
                        if not can_recover(name, error):
                            raise
                        if attempt >= node_retries or node_deadline-monotonic() <= 3:
                            update = self.degraded_update(name, state)
                            if update is not None:
                                degraded = True
                                break
                            raise
                        if reflections:
                            list(reflections.values())[-1]['outcome'] = 'not_resolved'
                        prior = list((state.get('reflection_history') or {}).values()) + list(reflections.values())
                        recovery_started = perf_counter()
                        async with asyncio.timeout(max(0, node_deadline-monotonic())):
                            key, recovery = await reflect(state, self, kind='failure', nodes=[name],
                                error=error, attempt=attempt+1, history=prior)
                            if any(row.get('problem_signature') == recovery['problem_signature']
                                   and row.get('evidence_signature') == recovery['evidence_signature']
                                   and row.get('strategy') == recovery['strategy'] for row in reflections.values()):
                                update = self.degraded_update(name, state)
                                if update is None:
                                    raise error
                                degraded = True
                                break
                            reflections[key] = recovery
                            current_repair_context.set(recovery)
                            await self.emit('node_retry', {**payload, 'attempt': attempt+1, 'status': 'running'})
                            record_elapsed('retry_ms', recovery_started, timings)
                    finally:
                        if attempt:
                            record_elapsed('retry_ms', attempt_started, timings)
            except GraphInterrupt:
                await self.emit('agent_decision', self.decide(
                    name, state, {}, 'clarify', '需要用户补充信息或确认', '收到答复后恢复检查点', observations))
                await self.emit('node_end', {**payload, 'status': 'interrupted',
                    'duration_ms': round((perf_counter()-started)*1000), 'message': '等待用户输入或确认',
                    'model_calls': len(calls), 'attempts': attempt+1, 'timings': timings,
                    'provider_request_attempts': sum(bool(row.get('provider_request_attempted')) for row in context_metrics),
                    'context_overflow_retries': sum(bool(row.get('overflow_retry')) for row in context_metrics)})
                raise
            except BaseException as error:
                message = str(error) if isinstance(error, (AgentError, AgentExecutionError)) else '节点执行已取消' if isinstance(error, asyncio.CancelledError) else '节点执行超时' if isinstance(error, TimeoutError) else '节点执行失败，请稍后重试'
                await self.emit('node_end', {**payload, 'status': 'cancelled' if isinstance(error, asyncio.CancelledError) else 'failed',
                    'duration_ms': round((perf_counter()-started)*1000), 'message': message,
                    'model_calls': len(calls), 'attempts': attempt+1, 'timings': timings,
                    'provider_request_attempts': sum(bool(row.get('provider_request_attempted')) for row in context_metrics),
                    'context_overflow_retries': sum(bool(row.get('overflow_retry')) for row in context_metrics)})
                if isinstance(error, asyncio.CancelledError):
                    raise
                await self.emit('agent_decision', self.decide(name, state, {}, 'stop',
                    getattr(error, 'code', None) or type(error).__name__, '保留检查点和已取得的证据', observations))
                if isinstance(error, AgentError):
                    error.stage = error.stage or name
                    raise
                code = 'node_timeout' if isinstance(error, TimeoutError) else getattr(error, 'code', None) or type(error).__name__
                raise AgentError(message, stage=name, code=code,
                                 retry_exhausted=getattr(error, 'retry_exhausted', False)) from error
            finally:
                current_model_calls.reset(token)
                current_context_metrics.reset(context_token)
                current_repair_context.reset(repair_token)
                current_node_deadline.reset(node_deadline_token)
                current_external_reserve.reset(reserve_token)
                current_timings.reset(timing_token)
                tool_observations.reset(observation_token)
                current_task_memory.reset(memory_token)
                route_policy.reset(routing_token)
                cost_policy.reset(cost_token)
                execution_policy.reset(execution_token)
            elapsed = round((perf_counter()-started)*1000)
            if reflections:
                last = list(reflections.values())[-1]
                if last['outcome'] == 'pending':
                    last['outcome'] = 'recovered'
                update = {**update, 'reflection_history': {**update.get('reflection_history', {}), **reflections}}
            decision = self.outcome(name, state, update, degraded, observations)
            update = {**update, **self.record(name, revision, 'degraded' if degraded else 'succeeded',
                                              elapsed, calls, context_metrics, timings, decision=decision)}
            if decision['decision'] in ('degrade', 'repair', 'clarify', 'switch_tool'):
                await self.emit('agent_decision', decision)
            if name in ('prepare', 'planner', 'reviewer', 'writer'):
                # 这些节点串行运行，避免并行节点同时覆盖共享的交接检查点。
                snapshot = {**state, **update, 'node_records': {**state.get('node_records', {}), **update['node_records']}}
                update = {**update, 'context_handoff': build_handoff(snapshot)}
            if context_metrics:
                await self.emit('context_compaction', {'node': name, 'revision': revision,
                    'estimated_saved_tokens': sum(row['estimated_saved_tokens'] for row in context_metrics),
                    'calls': context_metrics})
            await self.emit('node_end', {**payload, 'status': 'degraded' if degraded else 'succeeded', 'duration_ms': elapsed,
                                         'model_calls': len(calls), 'attempts': attempt+1, 'timings': timings,
                                         'provider_request_attempts': sum(bool(row.get('provider_request_attempted')) for row in context_metrics),
                                         'context_overflow_retries': sum(bool(row.get('overflow_retry')) for row in context_metrics),
                                         **({'message': update.get('degraded_fields', ['部分数据暂缺'])[-1]} if degraded else {})})
            if name == 'planner':
                await self.emit('decision', {'revision': update.get('revision', revision), 'decision': update['decision'],
                    'message': update['decision_reason'], 'repair_nodes': update.get('repair_nodes', [])})
            if name == 'reviewer':
                await self.emit('review', {'revision': revision, **update['review']})
            if name == 'event_monitor':
                await self.emit('travel_event_check', update['event_monitor'])
            return update
        return execute

    def timeout_for(self, name):
        # 单个外部来源不能占满整轮预算；超时后由 node() 的降级出口收敛交付。
        limits = self.execution_limits
        limit = min(self.node_timeout, limits.node_timeouts.get(name, limits.default_node_timeout))
        remaining = self.remaining()
        if remaining is not None:
            limit = min(limit, remaining - self.downstream_reserve(name))
        return max(.05, limit)

    def evidence_reusable(self, name, state):
        limits = self.execution_limits
        if name == 'accommodation':
            from app.agents.tools.hotel_tools import valid_hotel_search
            accommodation = state.get('accommodation') or {}
            quote = accommodation.get('price_calculation')
            if not quote:
                return not accommodation.get('data_status') and not accommodation.get('mcp_sources')
            if not evidence_is_current(quote.get('fetched_at'), limits.hotel_quote_ttl_seconds):
                return False
            reports = accommodation.get('mcp_sources', {}).values()
            return any(valid_hotel_search(report, state['requirements'], limits.hotel_quote_ttl_seconds)
                       for report in reports)
        if name == 'transport':
            rail = state.get('rail_plan') or {}
            return (not rail or rail.get('status') == 'skipped' or bool(rail.get('options') and
                    evidence_is_current(rail.get('fetched_at'), limits.route_quote_ttl_seconds)))
        if name == 'weather':
            forecast = state.get('weather') or {}
            return (forecast.get('status') not in ('available', 'partial') or
                    evidence_is_current(forecast.get('fetched_at'), limits.weather_ttl_seconds))
        if name == 'food':
            meals = (state.get('food') or {}).get('daily_meals', [])
            return all(evidence_is_current(meal.get('fetched_at'), self.food_policy.evidence_ttl_seconds)
                       for meal in meals if meal.get('query_status') == 'available' or meal.get('restaurant_id'))
        if name in ('route_transport', 'route_transport_initial'):
            legs = (state.get('transport_plan') or {}).get('legs', [])
            return all(evidence_is_current(leg.get('fetched_at'), limits.route_quote_ttl_seconds)
                       for leg in legs if leg.get('duration_source') in ('amap_mcp', 'rail_mcp'))
        return True

    def degraded_update(self, name, state):
        req = state.get('requirements') or {}
        labels = {'weather': '天气实时数据暂缺', 'weather_refresh': '天气实时数据暂缺',
            'transport': '交通数据暂缺', 'route_transport': '景点间交通数据暂缺',
            'route_transport_initial': '景点间交通数据暂缺', 'accommodation': '住宿数据暂缺',
            'food': '美食数据暂缺', 'route_optimizer': '路线优化未完成，保留原编排行序',
            'event_monitor': '出行事件实时监测暂缺', 'itinerary': '行程重排失败'}
        label = labels.get(name)
        if not label:
            if name == 'reviewer':
                from app.agents.nodes.reviewer_node import can_program_review, program_review
                return program_review(state) if can_program_review(state) else None
            if name == 'planner':
                # Planner 只在模型拆解/调整失败时走确定性安全路由；不再次
                # 调反思模型，避免 Planner 的超时被重试放大成整次失败。
                if state.get('user_change'):
                    return None  # 自然语言改需求无法安全猜测，要求用户重试。
                if state.get('monitor_events') and state.get('task'):
                    return {'decision': 'monitor',
                        'decision_reason': '规划器模型超时；按已授权的事件监测流程继续。',
                        'degraded_fields': ['规划器模型超时，已按确定性流程继续']}
                if 'task' not in state:
                    from app.agents.state import PlanningTask
                    from app.agents.routing import repair_closure
                    from datetime import date
                    departure = req.get('departure', '日期待核实')
                    try:
                        departure = date.fromisoformat(str(departure)).isoformat()
                    except ValueError:
                        pass
                    requirements_text = (f"目的地：{req.get('destination', '待核实')}；"
                        f"出发地：{req.get('origin') or '待核实'}；日期：{departure}；"
                        f"天数：{req.get('days', '待核实')}；人数：{req.get('people', '待核实')}；"
                        f"人均预算：{req.get('budget', '待核实')}元。")
                    interests = req.get('interests') or []
                    task = PlanningTask(goal=f"为用户规划{req.get('destination', '目的地')}行程。",
                        priorities=[*interests[:8], req.get('pace', '舒适适中')],
                        constraints=[requirements_text, *([req['notes']] if req.get('notes') else [])],
                        rationale='规划器模型未按时响应，使用已确认需求作为唯一任务约束。')
                    return {'task': task.model_dump(mode='json'), 'revision': 0,
                        'repair_nodes': repair_closure(['destination', 'weather']),
                        'decision': 'plan',
                        'decision_reason': '规划器模型超时；按已确认需求确定性调度专业节点。',
                        'degraded_fields': ['规划器模型超时，已按已确认需求继续']}
                if state.get('review'):
                    errors = [row for row in state['review'].get('issues', [])
                              if row.get('severity') == 'error']
                    if not errors:
                        return {'decision': 'write', 'decision_reason':
                            '规划器模型超时；当前审核无硬错误，继续生成攻略。',
                            'degraded_fields': ['规划器模型超时，已根据审核结果继续']}
                    from app.agents.nodes.planner_node import review_repair_budget_exhausted
                    remaining = self.remaining()
                    if (review_repair_budget_exhausted(state, errors, self)
                            or (remaining is not None and remaining <= self.downstream_reserve('itinerary')+5)):
                        reasons = '；'.join(row['message'] for row in errors[:3])
                        raise AgentError('审核修复预算已用完，仍有约束：'+reasons,
                                         stage='reviewer', code='repair_budget_exhausted', issues=errors)
                    from app.agents.routing import repair_closure
                    from app.agents.nodes.planner_node import review_repair_days
                    required = {node for row in errors for node in row.get('nodes', [])}
                    selected = repair_closure(required)
                    return {'revision': state.get('revision', 0)+1, 'repair_nodes': selected,
                        'itinerary_change': {**(state.get('itinerary_change') or {}),
                                             'replan_days': review_repair_days(state, errors)},
                        'decision': 'repair', 'decision_reason':
                            '规划器模型超时；依据程序审核结果执行最小范围修复。',
                        'degraded_fields': ['规划器模型超时，已按审核结果局部修复']}
                return None
            if name != 'writer':
                return None
            try:
                from app.agents.nodes.shared import make_final, build_days
                from app.agents.services.presentation import travel_brief
                from app.agents.services.guide_article import guide_recommendation
                from app.agents.nodes.writer_node import _template_content, require_passing_review
                require_passing_review(state)
                days = build_days(state)
                used = list(dict.fromkeys(c for day in days for stop in day['stops']
                    for c in stop.get('citation_ids', [])))
                summary, notice = travel_brief(state, days)
                req = state['requirements']
                writing = {'title': f"{req['destination']}{req['days']}日游", 'summary': summary,
                    'tips': [notice], 'cited_source_ids': used}
                final = make_final(state, writing)
                final['days'], final['budgetNotice'] = days, notice
                final['recommendation'] = guide_recommendation(final)
                content = _template_content(final)
                degraded_fields = list(dict.fromkeys([*state.get('degraded_fields', []),
                    '攻略文字生成失败，已使用结构化行程拼接基础版']))
                final.update(content, articleGenerated=True, quality='degraded', degraded=degraded_fields,
                    warnings=list(dict.fromkeys([*final.get('warnings', []), *degraded_fields])))
                guide = {'title': final['title'], 'summary': content['summary'], 'article': content['article'],
                    'degraded': degraded_fields}
                final['guide'] = guide
                return {'final': final, 'final_guide': guide, 'execution_status': 'completed',
                    'degraded_fields': ['攻略文字生成失败，已使用结构化行程拼接基础版']}
            except AgentError:
                raise
            except Exception:
                return None
        update = {'degraded_fields': [label]}
        if name in ('weather', 'weather_refresh'):
            update.update(weather={'status': 'unavailable', 'source': 'unavailable', 'days': {},
                'notice': '暂未取得实时数据，天气与户外安排待核实。'}, weather_analysis={})
        elif name == 'accommodation':
            update['accommodation'] = {'area': req.get('destination', '住宿区域待核实'),
                'reasons': ['住宿数据暂缺'], 'type': '待核实', 'per_person_night_cny': 0,
                'advice': '暂未取得实时住宿数据，酒店、房态与价格待核实。', 'hotels': [],
                'hotel_recommendations': [], 'selected_hotel_id': '', 'price_calculation': None,
                'inventory_status': 'unknown', 'bookable': False, 'data_status': 'unavailable'}
        elif name == 'food':
            from app.agents.nodes.food_node import unavailable_food
            update.update(unavailable_food(state, 'timeout'))
        elif name == 'transport':
            from app.agents.services.travel_windows import intercity_plan
            journey = intercity_plan(req)
            update.update(transport={'mode': '交通信息待核实', 'transfer_minutes': self.routing_policy.fallback_transfer_minutes,
                'daily_cny': None, 'daily_cny_source': 'unknown',
                'advice': ['暂未取得路线规划信息，交通方式、耗时与票价待核实。'],
                'route_constraints': [], 'mcp_sources': {}, 'rail_plan': {}, 'intercity_plan': journey,
                'data_status': 'unavailable'}, rail_plan={})
        elif name == 'route_optimizer':
            itinerary = state.get('itinerary') or {}
            update.update(route_optimization={'days': itinerary.get('days', []),
                'strategy': '路线优化暂不可用，沿用行程原顺序。', 'source_status': 'unchanged',
                'comparison': {}, 'optimization_reasons': ['路线优化失败，保留编排顺序。'],
                'infeasible_days': []}, itinerary=itinerary)
        elif name == 'itinerary':
            itinerary = state.get('itinerary') or {}
            if not itinerary.get('days'):
                return None
            from app.agents.services.budget_calculation import affordable_accommodation
            other_cost = ((state.get('food') or {}).get('estimated_cost_per_person') or 0) + (
                (state.get('transport') or {}).get('daily_cny') or 0)*req.get('days', 1)
            hotel = affordable_accommodation(state, other_cost)
            if hotel is None:
                return None
            update.update(itinerary=itinerary, accommodation=hotel,
                degraded_fields=['行程重排未完成，保留已有行程顺序并改用预算内住宿'])
        elif name in ('route_transport', 'route_transport_initial'):
            existing = dict(state.get('transport_plan') or {})
            from app.agents.services.route_query import RouteQuery
            from app.agents.services.itinerary_rules import route_request_signature
            if existing.get('request_signature') != route_request_signature(state):
                existing = {'legs': []}
            else:
                pairs = {(left['day'], left['name'], right['name']) for left, right in
                         RouteQuery._ordered_legs(state.get('itinerary', {}).get('detailed_days', []), {})}
                existing['legs'] = [leg for leg in existing.get('legs', []) if
                                    (leg.get('day'), leg.get('origin'), leg.get('destination')) in pairs
                                    and (leg.get('duration_source') not in ('amap_mcp', 'rail_mcp')
                                         or evidence_is_current(leg.get('fetched_at'),
                                                                self.execution_limits.route_quote_ttl_seconds))]
            existing['data_notice'] = ('沿用当前行程已取得的路线，其余路段待核实。' if existing.get('legs')
                                      else '暂未取得景点间路线规划信息，交通方式与耗时待核实。')
            update['transport_plan'] = existing
        elif name == 'event_monitor':
            from datetime import UTC, datetime
            update.update(event_monitor={'status': 'unavailable', 'checked_at': datetime.now(UTC).isoformat(),
                'events': [], 'impacts': [], 'needs_replan': False,
                'notice': '暂未取得实时出行事件数据，临时管制与闭园情况待核实。'},
                event_history=[*state.get('event_history', []), {'status': 'unavailable'}][-10:])
        return update

    @staticmethod
    def decide(name, state, update, action, reason, next_step, observations=()):
        days = (update.get('itinerary_change') or state.get('itinerary_change') or {}).get('replan_days', [])
        req = update.get('requirements') or state.get('requirements') or {}
        return DecisionRecord(decision=action, reason=reason, next_step=next_step,
            scope={'node': name, 'city': req.get('destination'), 'days': days,
                   'revision': state.get('revision', 0)},
            evidence=list(observations)[-24:]).model_dump(mode='json')

    def outcome(self, name, state, update, degraded, observations):
        from app.agents.services.reflection import fingerprint
        evidence = list(observations)
        if name == 'food':
            evidence.extend({'source': row.get('source'), 'date': row.get('date'), 'meal': row.get('meal_type'),
                             'status': row.get('query_status'), 'code': row.get('reason_code'),
                             'fetched_at': row.get('fetched_at'), 'record_id': row.get('restaurant_id')}
                            for row in update.get('food', {}).get('daily_meals', [])
                            if row.get('reason_code') not in ('not_scheduled', 'in_transit', 'disabled'))
        issues = update.get('review', {}).get('issues', [])
        issues = [row for row in issues if row.get('severity') == 'error']
        evidence.extend({'source': 'review', 'code': row.get('code'), 'day': row.get('day'),
                         'record_id': row.get('attraction_id')} for row in issues)
        needs_repair = (update.get('decision') == 'repair' or issues
                        or (update.get('event_monitor') or {}).get('needs_replan'))
        unavailable = (update.get('event_monitor') or {}).get('status') in ('partial', 'unavailable')
        if infeasible := (update.get('route_optimization') or {}).get('infeasible_days'):
            unavailable = True
            evidence.extend({'source': 'route_optimizer', 'day': row.get('day'), 'code': 'route_infeasible'}
                            for row in infeasible)
        if (update.get('travel_requirements') or {}).get('need_clarification'):
            action, reason, step = 'clarify', '旅行需求仍有缺项或冲突', '请求用户补充必需字段'
        elif needs_repair:
            action, reason, step = 'repair', update.get('decision_reason') or '发现可定位的行程约束冲突', '重新检查受影响日期与依赖节点'
        elif degraded or unavailable or (name == 'writer' and (update.get('final') or {}).get('quality') == 'degraded'):
            action, reason, step = 'degrade', '证据或服务不足，保留可用的部分', '未取得的资料保持待核实'
        else:
            action, reason, step = 'accept', update.get('decision_reason') or '当前步骤通过程序执行门槛', '交由下游继续核验'
        decision = self.decide(name, state, update, action, reason, step, evidence)
        same_problem = fingerprint([action, [(row.get('source'), row.get('status'), row.get('code'),
                                             row.get('date'), row.get('day')) for row in evidence]])
        prior = next((row.get('decision') for row in reversed(list(state.get('node_records', {}).values()))
                      if row.get('node') == name and row.get('decision')), None)
        return {**decision, 'problem_signature': same_problem, 'new_evidence': (
            prior is None or fingerprint(prior.get('evidence')) != fingerprint(decision['evidence'])),
            'same_problem': bool(prior and prior.get('problem_signature') == same_problem)}

    @staticmethod
    def record(name, revision, status, elapsed, calls, context_metrics=None, timings=None, *, decision=None):
        return {'node_records': {str(uuid4()): {'node': name, 'revision': revision, 'status': status,
            'duration_ms': elapsed, 'model_calls': len(calls), 'models': list(calls),
            'context_metrics': list(context_metrics or []), 'timings': dict(timings or {}),
            'decision': decision}}}

    @staticmethod
    def optional_result(name, state, expense_policy=None):
        req, options = state.get('requirements') or {}, state.get('agent_options') or {}
        if name == 'accommodation' and (req.get('days') == 1 or options.get('hotel_recommendations') is False):
            rate = (expense_policy or cost_policy.get()).unquoted_lodging_rate(req['budget']) if req.get('days', 1) > 1 else 0.
            return {'accommodation': {'area': req['destination'], 'reasons': ['本次不查询住宿推荐'],
                'type': '预算估算' if rate else '无需住宿', 'per_person_night_cny': rate,
                'advice': '住宿推荐未查询；如需住宿，该金额仅为规划预算估算。', 'hotels': [],
                'hotel_recommendations': [], 'selected_hotel_id': '', 'inventory_status': 'unknown', 'bookable': False}}
        if name in ('weather', 'weather_refresh') and options.get('weather') is False:
            return {'weather': {'status': 'unavailable', 'source': 'not_requested', 'days': {},
                'notice': '本次未启用天气查询，出行前请自行核实。'}, 'weather_analysis': {}}
        if name == 'route_optimizer' and options.get('route_optimization') is False:
            return {'route_optimization': {'days': state['itinerary']['days'], 'strategy': '保留已有行程顺序',
                                          'source_status': 'unchanged'}}
        if name == 'event_monitor' and options.get('event_monitor') is False:
            from datetime import UTC, datetime
            return {'event_monitor': {'status': 'not_configured', 'checked_at': datetime.now(UTC).isoformat(),
                'events': [], 'impacts': [], 'needs_replan': False, 'notice': '本次未查询旅行事件，临时关闭及中断未知。'}}
        return None
