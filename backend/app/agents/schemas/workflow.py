"""可选节点和可恢复人工决策的公开控制参数。"""
from typing import Annotated, Literal
from pydantic import Field, StrictBool, StrictStr, model_validator
from app.agents.state import Contract


class AgentOptions(Contract):
    hotel_recommendations: bool = True
    food_recommendations: bool = True
    weather: bool = True
    event_monitor: bool = True
    route_optimization: bool = True


class ContinueRequest(Contract):
    answer: StrictStr | None = Field(default=None, min_length=2, max_length=4000)
    approve: StrictBool | None = None

    @model_validator(mode='after')
    def one_decision(self):
        if (self.answer is None) == (self.approve is None):
            raise ValueError('必须且只能提供 answer 或 approve')
        return self


class MasterDispatch(Contract):
    goal: str = Field(min_length=1, max_length=500)
    steps: list[Literal['requirement_analysis']] = Field(min_length=1, max_length=4)
    rationale: str = Field(min_length=1, max_length=500)


class ReflectionPlan(Contract):
    diagnosis: str = Field(min_length=1, max_length=400)
    strategy: Literal['retry_service', 'repair_structure', 'targeted_repair', 'simplify_plan']
    corrections: list[Annotated[str, Field(min_length=1, max_length=500)]] = Field(min_length=1, max_length=6)
    verification: list[Annotated[str, Field(min_length=1, max_length=300)]] = Field(min_length=1, max_length=6)
