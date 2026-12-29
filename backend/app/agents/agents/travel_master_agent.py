"""旅行主智能体 - 任务规划编排"""
from langgraph.types import interrupt
from pydantic import BaseModel, ConfigDict, Field

from app.agents.contract import Agent
from app.agents.provider import AgentError
from app.agents.schemas.workflow import MasterDispatch


class MasterInput(BaseModel):
    model_config = ConfigDict(extra='forbid')
    user_input: str = Field(min_length=2, max_length=4000)
    user_profile: dict = Field(default_factory=dict)


class TravelMasterAgent(Agent[MasterInput, MasterDispatch]):
    name = 'TravelMaster'
    responsibility = '分析用户目标并调度旅行需求分析 Agent。'
    input_schema = MasterInput
    output_schema = MasterDispatch
    prompt_file = 'master_dispatch.txt'


async def travel_master(state, runtime):
    if state.get('user_input') and not state.get('requirements'):
        result = await TravelMasterAgent(runtime.model).execute({
            'user_input': state['user_input'], 'user_profile': state.get('user_profile') or {}})
        return {'master_plan': result.model_dump(mode='json'), 'execution_status': 'running'}
    return {'master_plan': {'goal': '按已提供的旅行条件调度专业智能体', 'steps': ['requirement_analysis'],
                            'rationale': '复用已验证结构化需求'}, 'execution_status': 'running'}


async def approval(state, runtime):
    if state.get('require_confirmation'):
        decision = interrupt({'kind': 'approval', 'message': '请确认这份已审核攻略，再生成最终结果。',
            'requirements': state['requirements'], 'budget': state.get('budget_plan', {}),
            'itinerary': state['itinerary']['days'], 'review': state['review']})
        if decision is not True:
            raise AgentError('用户未确认该方案，未生成或保存最终攻略')
    return {'human_approved': bool(state.get('require_confirmation')), 'execution_status': 'generating'}
