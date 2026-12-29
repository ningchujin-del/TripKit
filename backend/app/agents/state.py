"""共享的图状态契约，每个并行节点拥有独立的状态键。"""
from datetime import date
from typing import Annotated, Literal, TypedDict
from uuid import UUID
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


MAX_TRAVEL_DAYS = 14


class Contract(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True, allow_inf_nan=False)


class TravelRequirements(Contract):
    origin: str = Field(default='', max_length=100)
    destination: str = Field(min_length=1, max_length=100)
    departure: date
    days: int = Field(ge=1, le=14, strict=True)
    people: int = Field(ge=1, le=20, strict=True)
    budget: float = Field(gt=0, le=10_000_000, strict=True)
    pace: Literal['悠闲慢游', '舒适适中', '充实探索'] = '舒适适中'
    travel_type: str | None = Field(default=None, max_length=100)
    interests: list[str] = Field(default_factory=list, max_length=12)
    food_preference: list[str] = Field(default_factory=list, max_length=12)
    dietary_constraints: list[str] = Field(default_factory=list, max_length=12)
    accommodation_preference: str = Field(default='', max_length=200)
    transport_preference: str = Field(default='', max_length=200)
    notes: str = Field(default='', max_length=1000)

    @field_validator('interests')
    @classmethod
    def valid_interests(cls, values):
        if any(not 1 <= len(value) <= 50 for value in values):
            raise ValueError('旅行偏好长度无效')
        return list(dict.fromkeys(values))


class GenerateRequest(Contract):
    requirements: TravelRequirements | None = None
    user_input: str | None = Field(default=None, min_length=2, max_length=4000)
    require_confirmation: bool = False
    agent_options: dict[str, bool] = Field(default_factory=dict, max_length=5)
    request_id: UUID
    conversation_id: UUID | None = None
    user_change: str | None = Field(default=None, min_length=2, max_length=2000)
    monitor_events: bool = False

    @field_validator('agent_options')
    @classmethod
    def supported_options(cls, value):
        from app.agents.schemas.workflow import AgentOptions
        AgentOptions.model_validate(value)
        return value

    @model_validator(mode='after')
    def valid_input(self):
        if self.requirements is None and not self.user_input:
            raise ValueError('请提供旅游需求或自然语言输入')
        if self.requirements is not None and self.user_input:
            raise ValueError('结构化需求与自然语言输入只能提供一项')
        return self


class PlanningTask(Contract):
    goal: str = Field(min_length=1, max_length=500)
    priorities: list[str] = Field(max_length=12)
    constraints: list[str] = Field(max_length=12)
    rationale: str = Field(max_length=1000)


class RequirementAnalysis(Contract):
    summary: str = Field(min_length=1, max_length=500)
    preferences: list[str] = Field(max_length=12)
    constraints: list[str] = Field(max_length=12)
    clarification_needed: list[str] = Field(max_length=8)


class AttractionChoice(Contract):
    id: str = Field(min_length=1, max_length=40)
    name: str = Field(min_length=1, max_length=100)
    address: str = Field(max_length=200)
    description: str = Field(max_length=500)
    ticket_cny: float = Field(ge=0, le=1_000_000, strict=True)
    duration_minutes: int = Field(ge=15, le=480)
    area: str = Field(min_length=1, max_length=100)
    indoor: bool


class DestinationResult(Contract):
    attractions: list[AttractionChoice] = Field(min_length=1, max_length=30)
    advice: str = Field(max_length=1200)

    @field_validator('attractions')
    @classmethod
    def unique_ids(cls, rows):
        if len({row.id for row in rows}) != len(rows):
            raise ValueError('景点 ID 不能重复')
        return rows


class TransportResult(Contract):
    mode: str = Field(min_length=1, max_length=80)
    advice: list[str] = Field(min_length=1, max_length=10)
    route_constraints: list[str] = Field(max_length=10)


class AccommodationResult(Contract):
    area: str = Field(min_length=1, max_length=100)
    reasons: list[str] = Field(min_length=1, max_length=8)
    type: str = Field(max_length=100)
    per_person_night_cny: float = Field(ge=0, le=100000, strict=True)
    advice: str = Field(max_length=1000)
    selected_hotel_id: str = Field(default='', max_length=80)


class BudgetResult(Contract):
    hotel_per_night: float = Field(ge=0, le=100000, strict=True)
    food_per_day: float = Field(ge=0, le=100000, strict=True)
    transport_per_day: float = Field(ge=0, le=100000, strict=True)
    adjustments: list[str] = Field(max_length=10)
    assumptions: list[str] = Field(min_length=1, max_length=10)


class Visit(Contract):
    attraction_id: str = Field(min_length=1, max_length=40)
    time: str = Field(pattern=r'^([01]\d|2[0-3]):[0-5]\d$')
    duration: int = Field(ge=15, le=480)
    is_optional: bool = False


class DaySchedule(Contract):
    day: int = Field(ge=1, le=14)
    title: str = Field(min_length=1, max_length=100)
    visits: list[Visit] = Field(min_length=0, max_length=6)


class RouteOptimizationResult(Contract):
    days: list[DaySchedule] = Field(min_length=1, max_length=14)
    strategy: str = Field(min_length=1, max_length=500)
    source_status: Literal['coordinates', 'area_grouping', 'unchanged', 'amap_mcp', 'mixed', 'planning_estimate']
    comparison: dict = Field(default_factory=dict)
    optimization_reasons: list[str] = Field(default_factory=list, max_length=30)
    infeasible_days: list[dict] = Field(default_factory=list, max_length=14)


class ItineraryResult(Contract):
    days: list[DaySchedule] = Field(min_length=1, max_length=14)


class Issue(Contract):
    code: str = Field(min_length=1, max_length=60)
    severity: Literal['error', 'warning']
    message: str = Field(min_length=1, max_length=1000)
    nodes: list[Literal['destination', 'transport', 'weather', 'accommodation', 'food', 'budget', 'itinerary', 'route_optimizer']] = Field(min_length=1, max_length=8)
    category: Literal['other', 'preference', 'data_gap', 'opening_hours', 'budget', 'intercity', 'requirement', 'content_conflict'] = 'other'
    day: int | None = Field(default=None, ge=1, le=14)
    attraction_id: str | None = Field(default=None, max_length=50)
    evidence: str = Field(default='', max_length=1000)


class ReviewResult(Contract):
    issues: list[Issue] = Field(max_length=30)
    overall_score: int = Field(default=100, ge=0, le=100)
    requirement_score: int = Field(default=100, ge=0, le=100)
    budget_score: int = Field(default=100, ge=0, le=100)
    time_score: int = Field(default=100, ge=0, le=100)
    route_score: int = Field(default=100, ge=0, le=100)
    information_score: int = Field(default=100, ge=0, le=100)
    problems: list[str] = Field(default_factory=list, max_length=30)
    suggestions: list[str] = Field(default_factory=list, max_length=30)
    passed: bool = True
    retry_agents: list[Literal['destination', 'transport', 'weather', 'accommodation', 'food', 'budget', 'itinerary', 'route_optimizer']] = Field(default_factory=list, max_length=8)


class RepairDecision(Contract):
    nodes: list[Literal['destination', 'transport', 'weather', 'accommodation', 'food', 'budget', 'itinerary', 'route_optimizer']] = Field(min_length=1, max_length=8)
    rationale: str = Field(max_length=1000)


class WritingResult(Contract):
    title: str = Field(min_length=1, max_length=80)
    summary: str = Field(min_length=1, max_length=600)
    tips: list[str] = Field(max_length=15)
    cited_source_ids: list[str] = Field(default_factory=list, max_length=20)


def merge_node_records(left, right):
    return {**(left or {}), **(right or {})}


def merge_degraded_fields(left, right):
    return list(dict.fromkeys([*(left or []), *(right or [])]))


class TravelState(TypedDict, total=False):
    # 基础需求收集契约，从用户输入依次进入总控和需求智能体。
    user_input: str
    user_change: str | None
    agent_options: dict
    require_confirmation: bool
    human_approved: bool
    clarification_round: int
    retrieval_attempt: int
    node_records: Annotated[dict, merge_node_records]
    degraded_fields: Annotated[list[str], merge_degraded_fields]
    critic_exhausted: bool
    user_profile: dict
    previous_requirements: dict
    travel_requirements: dict
    destination_info: dict
    itinerary_plan: dict
    itinerary_options: dict
    weather_context: dict
    itinerary: dict
    transport_plan: dict
    itinerary_route_observations: dict
    rail_plan: dict
    hotel_plan: dict
    food_plan: dict
    dining_progress: dict
    budget_plan: dict
    route_plan: dict
    critic_result: dict
    final_guide: dict
    execution_status: str
    errors: list[dict]
    master_plan: dict
    requirements_revision: int
    repair_cycle: int
    requirements: dict
    catalog: list[dict]
    knowledge: dict
    pipeline_trace: list[dict]
    react_observation: dict
    task: dict
    requirement_analysis: dict
    destination: dict
    transport: dict
    weather: dict
    weather_analysis: dict
    event_monitor: dict
    event_history: list[dict]
    event_constraints: dict
    event_replans: int
    monitor_events: bool
    accommodation: dict
    budget: dict
    itinerary: dict
    food: dict
    route_optimization: dict
    memory_context: dict
    graph_version: int
    travel_tasks: Annotated[dict, merge_node_records]
    specialist_decisions: Annotated[dict, merge_node_records]
    specialist_memory: dict
    context_handoff: dict
    review: dict
    review_history: list[dict]
    reflection: dict
    reflection_history: Annotated[dict, merge_node_records]
    adjustment_history: list[dict]
    itinerary_change: dict
    revision: int
    repair_nodes: list[str]
    decision: str
    decision_reason: str
    final: dict
