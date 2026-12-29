"""旅行子图共用的任务契约、工具执行和决策循环。"""
import asyncio
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from time import monotonic
from typing import Callable, Literal, TypedDict
from uuid import uuid4

from langgraph.graph import END, START, StateGraph
from pydantic import Field

from app.agents.contract import RuntimeProtocol
from app.agents.provider import AgentError
from app.agents.services.observations import DecisionRecord
from app.agents.services.reflection import fingerprint
from app.agents.state import Contract, TravelRequirements, TravelState, merge_degraded_fields, merge_node_records
from app.agents.tools.tool_registry import travel_tool_scope


class TravelTask(Contract):
    id: str
    agent: Literal['destination', 'itinerary', 'trip_services']
    kind: str
    dates: list[str]
    locked_dates: list[str]
    trip_dates: list[str]
    constraints: dict
    dependencies: dict[str, str]
    max_calls: int = Field(ge=1, le=12)
    seconds: float = Field(gt=0, le=600)

    def validate_scope(self, state):
        requirements = TravelRequirements.model_validate(state['requirements']).model_dump(mode='json')
        start = date.fromisoformat(requirements['departure'])
        dates = [(start + timedelta(days=i)).isoformat() for i in range(requirements['days'])]
        if (requirements != self.constraints or dates != self.trip_dates
                or set(self.dates) & set(self.locked_dates)
                or set(self.dates) | set(self.locked_dates) != set(dates)):
            raise ValueError('旅行工具的日期或城市范围与已确认任务不一致')


@dataclass(frozen=True)
class Capability:
    handler: Callable
    result: str
    services: tuple[str, ...] = ()
    node: str | None = None
    alternative: bool = False
    validate: Callable | None = None
    writes: tuple[str, ...] = ()


@dataclass(frozen=True)
class TaskPhase:
    tools: dict[str, Capability]
    choose: Callable
    dependencies: tuple[str, ...] = ()
    hydrate: Callable | None = None
    inputs: tuple[str, ...] = ()
    memory_keys: tuple[str, ...] = ()


class ReactState(TypedDict, total=False):
    task: dict
    context: dict
    memory: dict
    updates: dict
    decisions: list[dict]
    used: list[str]
    elapsed: float
    selected: str | None
    observation: dict


def _merge(context, update):
    merged = {**context, **update}
    for key, reducer in (('node_records', merge_node_records),
                         ('reflection_history', merge_node_records), ('degraded_fields', merge_degraded_fields)):
        if key in update:
            merged[key] = reducer(context.get(key), update[key])
    return merged


def _decision(action, reason, task, evidence, next_step):
    return DecisionRecord(decision=action, reason=reason, evidence=evidence,
        scope={'agent': task.agent, 'task_type': task.kind, 'dates': task.dates,
               'locked_dates': task.locked_dates, 'city': task.constraints['destination']},
        next_step=next_step).model_dump(mode='json')


def _phase_context(state, phase):
    fields = _TASK_FIELDS | set(phase.inputs) | set(phase.dependencies)
    context = {key: state[key] for key in sorted(fields) if key in state}
    relevant = {tool.node or name for name, tool in phase.tools.items()}
    prior = {}
    for key, record in reversed(list(state.get('node_records', {}).items())):
        node = record['node']
        if node in relevant and record.get('decision'):
            prior[key] = {'node': node, 'decision': record['decision']}
            relevant.remove(node)
            if not relevant:
                break
    if prior:
        context['node_records'] = prior
    return context


class TravelSpecialist:
    """每个任务在自己的子图命名空间内执行，父图只接收工具的增量结果。"""

    def __init__(self, runtime: RuntimeProtocol):
        self.runtime = runtime
        self._phases = {}
        self._graph = self._compile()

    def bind(self, kind, phase):
        runtime = self.runtime
        for name, tool in phase.tools.items():
            runtime.tools.register_travel(self, kind, name,
                runtime.node(tool.node or name, tool.handler))
        self._phases[kind] = phase

        async def dispatch(state):
            requirements = TravelRequirements.model_validate(state['requirements']).model_dump(mode='json')
            start = date.fromisoformat(requirements['departure'])
            dates = [(start+timedelta(days=i)).isoformat() for i in range(requirements['days'])]
            affected = (state.get('itinerary_change') or {}).get('replan_days') or list(range(1, len(dates)+1))
            if any(type(day) is not int or not 1 <= day <= len(dates) for day in affected):
                raise ValueError('旅行任务调整日期超出已确认范围')
            dependencies = {key: fingerprint(state[key]) for key in phase.dependencies if key in state}
            if len(dependencies) != len(phase.dependencies):
                raise AgentError('旅行任务缺少前置结果', code='specialist_dependency_missing')
            task = TravelTask(id=uuid4().hex, agent=self.agent, kind=kind, constraints=requirements,
                dates=[stamp for day, stamp in enumerate(dates, 1) if day in affected],
                locked_dates=[stamp for day, stamp in enumerate(dates, 1) if day not in affected],
                trip_dates=dates, dependencies=dependencies, max_calls=len(phase.tools),
                seconds=runtime.execution_limits.specialist_timeout_seconds)
            memory = (state.get('specialist_memory') or {}).get(self.agent, {})
            outcome = await self._graph.ainvoke({'task': task.model_dump(mode='json'),
                'context': _phase_context(state, phase),
                'memory': {key: memory[key] for key in phase.memory_keys if key in memory}})
            saved_task = outcome['task']
            delivered = {key: value for key, value in outcome['updates'].items() if key not in _TOOL_INPUTS}
            return {**delivered, 'travel_tasks': {saved_task['id']: saved_task},
                    'specialist_decisions': {saved_task['id']: outcome['decisions']}}

        return dispatch

    def _compile(self):
        runtime = self.runtime
        graph = StateGraph(ReactState)

        def select(phase, context, used):
            capability = phase.choose(context, used)
            if capability is not None and (not isinstance(capability, str) or capability not in phase.tools):
                raise AgentError('旅行任务选择了未注册的工具', stage='specialist', code='tool_not_registered')
            return capability

        def read(state):
            task = TravelTask.model_validate(state['task'])
            if task.agent != self.agent or task.kind not in self._phases:
                raise ValueError('子智能体无权接收此旅行任务')
            phase = self._phases[task.kind]
            context = state['context']
            task.validate_scope(context)
            if any(key not in context or fingerprint(context[key]) != version
                   for key, version in task.dependencies.items()):
                raise ValueError('任务依赖已变更，需由主智能体重新调度')
            remembered, references = (phase.hydrate(context, state.get('memory', {}), runtime)
                                      if phase.hydrate else ({}, []))
            decisions = [_decision('reuse', '读取同一会话中仍适用的子智能体资料', task,
                [{'source': 'specialist_memory', 'references': references}], '核对证据与当前约束')] if references else []
            return {'updates': remembered, 'used': [], 'elapsed': 0, 'decisions': decisions}

        def choose(state):
            task = TravelTask.model_validate(state['task'])
            phase = self._phases[task.kind]
            context = _merge(state['context'], state['updates'])
            capability = select(phase, context, state['used'])
            if capability is None:
                return {'selected': None}
            if capability in state['used'] or len(state['used']) >= task.max_calls:
                action, reason = 'stop', '已执行同一方案或已达到任务调用上限'
            elif state['elapsed'] >= task.seconds or runtime.remaining() == 0:
                action, reason = 'degrade', '子图时间预算已用尽'
            else:
                return {'selected': capability}
            if phase.tools[capability].result not in state['updates'] or not phase.tools[capability].alternative:
                raise AgentError(reason, stage=phase.tools[capability].node or capability, code='specialist_budget')
            return {'selected': None, 'decisions': [*state['decisions'],
                _decision(action, reason, task, [], '返回已取得的结果')]}

        async def execute(state):
            task = TravelTask.model_validate(state['task'])
            phase = self._phases[task.kind]
            name = state['selected']
            tool = phase.tools.get(name) if isinstance(name, str) else None
            if tool is None:
                raise AgentError('检查点中的旅行工具未注册', stage='specialist', code='tool_not_registered')
            context = _merge(state['context'], state['updates'])
            started = monotonic()
            timed_out = False
            token = travel_tool_scope.set((task, tool.services))
            try:
                async with asyncio.timeout(max(.01, task.seconds - state['elapsed'])):
                    update = await runtime.tools.invoke_travel(self, task, name, context)
            except TimeoutError:
                timed_out = True
                update = runtime.degraded_update(tool.node or name, context)
                if update is None:
                    raise AgentError('旅行工具超时，无法完成该任务', stage=tool.node or name,
                                     code='specialist_timeout') from None
            finally:
                travel_tool_scope.reset(token)
            result = update.get(tool.result, context.get(tool.result))
            permitted = _OUTPUT_FIELDS & (_TELEMETRY_FIELDS | {tool.result, *tool.writes})
            if (not isinstance(result, dict) or set(update) - permitted
                    or (tool.validate and not tool.validate(task, result))):
                raise AgentError('旅行工具返回的结构不符合约定', stage=tool.node or name, code='tool_result_invalid')
            records = list(update.get('node_records', {}).values())
            decision = (records[-1].get('decision') or {}) if records else {}
            evidence = decision.get('evidence', []) or [{'source': name, 'status': result.get('status', 'processed'),
                'fetched_at': result.get('fetched_at'), 'references': [fingerprint(result)]}]
            if timed_out:
                evidence.append({'source': name, 'status': 'unknown', 'code': 'specialist_timeout'})
            observation = {'evidence': evidence, 'tool': name, 'timeout': timed_out,
                           'degraded': bool(update.get('degraded_fields')) or decision.get('decision') == 'degrade',
                           'observed_at': datetime.now(UTC).isoformat(), 'status': result.get('status')}
            if tool.result == 'event_monitor' and result.get('needs_replan'):
                observation['impacts'] = [row for row in result.get('impacts', []) if row.get('requires_replan')]
            return {'updates': _merge(state['updates'], update), 'observation': observation,
                    'used': [*state['used'], name], 'elapsed': state['elapsed'] + monotonic()-started}

        async def observe(state):
            task = TravelTask.model_validate(state['task'])
            phase = self._phases[task.kind]
            context = _merge(state['context'], state['updates'])
            following = select(phase, context, state['used'])
            observed = state['observation']
            impacts = observed.get('impacts', [])
            if impacts:
                action, reason = 'repair', '已核实的旅行风险与当前日期或路段冲突'
                following = '主智能体局部重排'
            elif following and following != observed['tool'] and phase.tools[following].alternative:
                action, reason = 'switch_tool', '当前证据覆盖不足，改用范围内的备用方案'
            elif following and (observed['degraded'] or observed.get('status') in ('empty', 'unavailable', 'no_result')):
                action, reason = 'repair', '存在未核实项，继续执行允许的下游校验'
            elif observed['degraded'] or observed['timeout'] or observed.get('status') == 'unavailable':
                action, reason = 'degrade', '保留现有可用证据及未覆盖项'
            else:
                action, reason = 'accept', '工具结果已通过任务交付检查'
            decision = _decision(action, reason, task, observed['evidence'], following or '交回主智能体')
            if impacts:
                decision['scope']['affected_dates'] = sorted({task.trip_dates[row['day']-1] for row in impacts})
                decision['scope']['affected_routes'] = [{**row['route'], 'date': task.trip_dates[row['day']-1]}
                                                        for row in impacts if row.get('route')]
            decision.update(tool=observed['tool'], observed_at=observed['observed_at'])
            if action in ('switch_tool', 'repair', 'degrade'):
                await runtime.emit('agent_decision', {'node': phase.tools[observed['tool']].node or observed['tool'],
                                                      'revision': context.get('revision', 0), **decision})
            return {'decisions': [*state['decisions'], decision]}

        graph.add_node('read_task_and_memory', read)
        graph.add_node('choose_tool', choose)
        graph.add_node('execute_tool', execute)
        graph.add_node('observe_result', observe)
        graph.add_edge(START, 'read_task_and_memory')
        graph.add_edge('read_task_and_memory', 'choose_tool')
        graph.add_conditional_edges('choose_tool', lambda state: 'execute_tool' if state['selected'] else END,
                                    ['execute_tool', END])
        graph.add_edge('execute_tool', 'observe_result')
        graph.add_edge('observe_result', 'choose_tool')
        return graph.compile(name=self.agent)


_TASK_FIELDS = frozenset({'requirements', 'agent_options', 'revision', 'repair_cycle', 'repair_nodes',
    'itinerary_change', 'event_constraints', 'reflection', 'reflection_history', 'memory_context'})

_TOOL_INPUTS = frozenset({'rail_memory_plan', 'hotel_memory_search', 'knowledge_probe', 'scenic_memory_sources',
                          'weather_memory_reused', 'event_memory_feed'})
_MAIN_FIELDS = frozenset({'requirements', 'agent_options', 'task', 'revision', 'repair_cycle', 'repair_nodes',
    'event_constraints', 'itinerary_change', 'travel_requirements', 'memory_context', 'specialist_memory',
    'graph_version', 'travel_tasks', 'specialist_decisions', 'require_confirmation', 'human_approved',
    'review', 'review_history', 'final', 'final_guide', 'decision', 'decision_reason'})
_OUTPUT_FIELDS = (TravelState.__annotations__.keys() | _TOOL_INPUTS) - _MAIN_FIELDS
_TELEMETRY_FIELDS = frozenset({'node_records', 'reflection_history', 'degraded_fields'})
