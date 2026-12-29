"""解析和校验自然语言与表单旅行需求。"""
from datetime import date, datetime
from zoneinfo import ZoneInfo

from langgraph.types import interrupt
from pydantic import BaseModel, ConfigDict, Field

from app.agents.contract import Agent
from app.agents.memory.conversation_memory import task_memory
from app.agents.provider import AgentError
from app.agents.schemas.travel_requirements import RequirementExtraction
from app.agents.state import RequirementAnalysis, TravelRequirements


class RequirementInput(BaseModel):
    model_config = ConfigDict(extra='forbid')
    user_input: str = Field(min_length=2, max_length=4000)
    user_profile: dict = Field(default_factory=dict)
    dispatch_goal: str = Field(min_length=1, max_length=500)
    previous_requirements: dict = Field(default_factory=dict)
    conversation_memory: dict = Field(default_factory=dict)
    reference_date: date = Field(default_factory=date.today)


class _RequirementParser(Agent[RequirementInput, RequirementExtraction]):
    name = 'Requirement'
    responsibility = '从自然语言中提取旅行条件，缺失的必需字段应请求用户补充。'
    input_schema = RequirementInput
    output_schema = RequirementExtraction
    prompt_file = 'requirement_extraction.txt'

    async def execute(self, payload: dict) -> RequirementExtraction:
        result = await super().execute(payload)
        previous = payload.get('previous_requirements') or {}
        updated = set(result.updated_fields)
        merged = result.model_dump(mode='python')
        # 只有当前请求明确修改的字段才替换历史值，其余字段由程序保留。
        for field in (
            'destination', 'departure_city', 'travel_date', 'travel_days',
            'traveler_count', 'total_budget', 'per_person_budget', 'interests',
            'travel_style', 'traveler_age_groups', 'physical_intensity',
            'transport_preference', 'accommodation_preference',
            'food_preference', 'dietary_constraints', 'special_requirements',
        ):
            prior = previous.get(field)
            if prior is not None and field not in updated:
                merged[field] = prior
        # 用户修改一项预算后，按保留的出行人数推导另一项，避免旧值与新预算发生冲突。
        budget_changed = updated & {'total_budget', 'per_person_budget'}
        if budget_changed == {'total_budget'}:
            merged['per_person_budget'] = None
        elif budget_changed == {'per_person_budget'}:
            merged['total_budget'] = None
        if len(budget_changed) == 1:
            merged['conflicts'] = [text for text in merged['conflicts']
                if text != '总预算与人均预算乘以出行人数不一致']
        if previous:
            # 合并历史需求后，根据实际生效的需求重新检查缺项。
            merged['need_clarification'] = False
            merged['clarification_questions'] = []
        return RequirementExtraction.model_validate(merged)


async def requirement_analysis(state, runtime):
    """编排前归一化已校验的表单字段，保留用户的硬性约束。"""
    requirements = state['requirements']
    preferences = list(requirements.get('interests', []))
    constraints = [requirements['pace']] if requirements.get('pace') else []
    saved = task_memory(state, 'requirement').get('saved_preferences', {})
    if not preferences:
        preferences = list(saved.get('favorite_attraction_categories', []))[:12]
    result = RequirementAnalysis.model_validate({
        'summary': f"{requirements.get('destination', '')}{requirements.get('days', '')}日行程，"
                   f"{requirements.get('people', '')}人，预算按每人¥{requirements.get('budget', '')}执行。",
        'preferences': preferences,
        'constraints': constraints,
        'clarification_needed': [],
    }).model_dump(mode='json')
    return {'requirement_analysis': result}


async def requirements_node(state, runtime):
    if state.get('requirements'):
        return await requirement_analysis(state, runtime)
    extracted = await _RequirementParser(runtime.model).execute({
        'user_input': state['user_input'], 'user_profile': state.get('user_profile') or {},
        'dispatch_goal': state['master_plan']['goal'],
        'previous_requirements': state.get('previous_requirements') or {},
        'conversation_memory': task_memory(state, 'requirement'),
        'reference_date': datetime.now(ZoneInfo('Asia/Shanghai')).date(),
    })
    return {'travel_requirements': extracted.model_dump(mode='json')}


def requirement_route(state):
    result = state.get('travel_requirements') or {}
    return 'clarify' if not state.get('requirements') and result.get('need_clarification') else 'prepare'


async def clarification(state, runtime):
    if state.get('clarification_round', 0) >= runtime.max_clarifications:
        raise AgentError('需求补充次数已达上限，请整理出行日期、天数、人数和预算后重新提交')
    extracted = state['travel_requirements']
    answer = interrupt({'kind': 'clarification', 'questions': extracted['clarification_questions'],
                        'missing_fields': extracted['missing_fields'], 'conflicts': extracted['conflicts']})
    if not isinstance(answer, str) or not 2 <= len(answer.strip()) <= 4000:
        raise AgentError('请使用文字补充当前旅行需求')
    return {'user_input': answer, 'previous_requirements': extracted,
            'clarification_round': state.get('clarification_round', 0)+1}


async def prepare(state, runtime):
    if state.get('requirements'):
        req = state['requirements']
    else:
        data = RequirementExtraction.model_validate(state['travel_requirements'])
        if data.need_clarification:
            raise AgentError('需求尚未完整，不能进入规划阶段')
        pace = data.travel_style if data.travel_style in ('悠闲慢游', '舒适适中', '充实探索') else '舒适适中'
        req = TravelRequirements.model_validate({
            'destination': data.destination, 'origin': data.departure_city or '',
            'departure': data.travel_date, 'days': data.travel_days, 'people': data.traveler_count,
            'budget': data.per_person_budget, 'pace': pace, 'interests': data.interests,
            'travel_type': data.travel_style, 'food_preference': data.food_preference,
            'dietary_constraints': data.dietary_constraints,
            'accommodation_preference': data.accommodation_preference or '',
            'transport_preference': data.transport_preference or '',
            'notes': '；'.join(data.special_requirements)[:1000],
        }).model_dump(mode='json')
    update = {'requirements': req}
    if runtime.prepare_requirements:
        update.update(await runtime.prepare_requirements(req))
    # 标准摘要只根据已校验需求刷新，以当前生效的需求为准。
    update.update(await requirement_analysis({**state, **update}, runtime))
    return update
