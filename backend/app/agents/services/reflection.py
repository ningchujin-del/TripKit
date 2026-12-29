import asyncio
import hashlib
import json
from pathlib import Path
from uuid import uuid4
import httpx
from pydantic import ValidationError
from app.agents.provider import AgentError
from app.agents.schemas.workflow import ReflectionPlan
from app.agents.services.presentation import public_text
from app.agents.services.observations import tool_observations


PROMPT = (Path(__file__).resolve().parents[1] / 'prompts' / 'self_reflection.txt').read_text(encoding='utf-8')
RECOVERABLE_NODES = {'travel_master', 'requirement', 'planner', 'knowledge', 'destination', 'transport',
    'accommodation', 'food', 'itinerary', 'route_optimizer', 'route_transport_initial', 'route_transport',
    'reviewer', 'weather', 'weather_refresh', 'writer'}
TRANSIENT_CODES = {'model_unavailable', 'model_rate_limited', 'model_timeout', 'model_output_invalid',
    'model_output_truncated', 'review_service_unavailable', 'itinerary_constraints'}
TERMINAL_CODES = {'model_not_configured', 'model_access_denied', 'model_request_invalid',
    'context_budget_exceeded', 'requirements_invalid', 'constraints_infeasible', 'evidence_invalid',
    'review_constraints', 'repair_budget_exhausted', 'replacement_candidates_missing',
    'replacement_scope_invalid', 'replacement_scope_conflict', 'attraction_change_conflict', 'budget_reservations'}


def can_recover(name, error):
    from app.agents.contract import AgentExecutionError
    if name not in RECOVERABLE_NODES:
        return False
    code = getattr(error, 'code', None)
    if name == 'reviewer' and code == 'context_budget_exceeded':
        return True
    if code in TERMINAL_CODES:
        return False
    text = str(error) if isinstance(error, (AgentError, AgentExecutionError)) else ''
    if any(word in text for word in ('权限', '授权', '取消', '配置', '未确认', '已停止', '达到上限',
            '超过系统允许', '指定的调整日期', '无法安排', '整次行程至少', '均无法', '不存在的来源',
            '资料已失效', '不一致', '更换目的地', '缺少旅游', '缺少目的地', '缺少已验证')):
        return False
    if code in TRANSIENT_CODES or isinstance(error, (TimeoutError, httpx.TransportError)):
        return True
    if isinstance(error, httpx.HTTPStatusError):
        return error.response.status_code == 429 or error.response.status_code >= 500
    return isinstance(error, (AgentError, AgentExecutionError, ValidationError))


def fingerprint(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True, default=str).encode()).hexdigest()


def _fallback(kind, repeated, error=None):
    if kind == 'failure':
        code = getattr(error, 'code', None)
        invalid = isinstance(error, ValidationError) or code in ('ValidationError', 'model_output_invalid', 'model_output_truncated')
        transient = isinstance(error, (TimeoutError, httpx.HTTPError)) or code in (
            'model_unavailable', 'model_timeout', 'model_rate_limited', 'review_service_unavailable')
        if invalid or transient:
            return ReflectionPlan(diagnosis='输出结构需修正' if invalid else '本次调用未完成，保留已取得的数据后恢复执行',
                strategy='repair_structure' if invalid else 'retry_service',
                corrections=['仅重试当前步骤，复用已核验的数据；修正无效结构，精简非必要文字，不更改旅行硬约束。'],
                verification=['重新通过结构与事实校验，未完成的查询仍标为未知。'])
    return ReflectionPlan(diagnosis='上次修正未消除问题，需简化安排' if repeated else '当前方案存在可定位的约束冲突',
        strategy='simplify_plan' if repeated else 'targeted_repair',
        corrections=['按问题对应日期减少非必选活动，保留锁定日期；使用已核验的低价候选并重新核算费用。' if repeated
            else '仅修复当前审核指出的具体问题，保留其余已核验安排与价格记录。'],
        verification=['逐项重验原问题，保持日期、预算、来源与用户硬约束。'])


async def reflect(state, runtime, *, kind, nodes, errors=None, error=None, attempt=1, history=None):
    history = [row for row in (history or []) if row.get('kind') == kind and set(row.get('nodes', [])) & set(nodes)]
    errors = errors or []
    failure = {'code': getattr(error, 'code', None) or type(error).__name__,
        'message': public_text(str(error), '当前步骤未通过校验')} if error is not None else None
    if isinstance(error, ValidationError):
        failure['fields'] = [{'path': list(row['loc']), 'type': row['type']}
            for row in error.errors(include_input=False, include_url=False)[:8]]
    signature = fingerprint({'kind': kind, 'nodes': nodes, 'errors': errors, 'failure': failure})
    evidence_signature = fingerprint(sorted({(row.get('source') or '', row.get('code') or '',
        row.get('status') or '', tuple(row.get('references', ()))) for row in tool_observations.get() or []}))
    if kind == 'review':
        evidence_signature = fingerprint({
            'scenic': sorted(hit['citation'] for hit in state.get('knowledge', {}).get('sources', []) if hit.get('citation')),
            'legs': [{key: row.get(key) for key in ('day', 'origin', 'destination', 'duration', 'duration_source')}
                     for row in state.get('transport_plan', {}).get('legs', [])],
            'budget': [{key: row.get(key) for key in ('day', 'item_name', 'amount', 'source', 'included_in_total')}
                       for row in state.get('budget_plan', {}).get('line_items', [])],
        })
    repeated = any(row.get('problem_signature') == signature for row in history)
    plan = _fallback(kind, repeated, error)
    origin = 'rules'
    observation = {'kind': kind, 'nodes': nodes, 'attempt': attempt, 'failure': failure,
        'requirements': state.get('requirements', {}), 'issues': errors,
        'previous_attempts': [{key: row.get(key) for key in ('strategy', 'diagnosis', 'corrections', 'outcome', 'resolved', 'remaining')}
            for row in history[-3:]],
        'same_problem_repeated': repeated,
        'current_plan': state.get('itinerary', {}).get('days', []),
        'verified_budget': {key: state.get('budget_plan', {}).get(key)
            for key in ('estimated_total_cost', 'per_person_cost', 'is_over_budget')},
        'allowed_attractions': [{key: row.get(key) for key in ('id', 'name', 'ticket_cny', 'ticket_price_known', 'opening_hours')}
            for row in state.get('destination', {}).get('attractions', [])]}
    transient = kind == 'failure' and plan.strategy == 'retry_service'
    if not transient:
        try:
            async with asyncio.timeout(min(15, max(1, runtime.node_timeout*.2))):
                result = await runtime.model.structured('Reflection', PROMPT, observation, ReflectionPlan)
                candidate = result if isinstance(result, ReflectionPlan) else ReflectionPlan.model_validate(result)
                strategy = 'simplify_plan' if repeated and plan.strategy in ('targeted_repair', 'simplify_plan') else plan.strategy
                plan = candidate.model_copy(update={'strategy': strategy})
                origin = 'model'
        except Exception:
            pass
    record = {**plan.model_dump(mode='json'), 'kind': kind, 'nodes': sorted(nodes), 'attempt': attempt,
        'revision': state.get('revision', 0), 'repair_cycle': state.get('repair_cycle', 0),
        'problem_signature': signature,
        'evidence_signature': evidence_signature,
        'plan_signature': fingerprint(state.get('itinerary', {}).get('days', [])),
        'issue_codes': sorted({row['code'] for row in errors}), 'source': origin, 'outcome': 'pending'}
    await runtime.emit('node_reflection', {'node': nodes[0] if kind == 'failure' else 'planner',
        'status': 'running', 'revision': state.get('revision', 0), 'reflection': record})
    return str(uuid4()), record
