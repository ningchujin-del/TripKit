from uuid import UUID
from typing import Literal
from pydantic import Field
from app.agents.state import Contract, MAX_TRAVEL_DAYS


class LongTermPreferenceProfile(Contract, allow_inf_nan=True):
    common_travel_types: list[str] = Field(default_factory=list, max_length=12)
    favorite_attraction_categories: list[str] = Field(default_factory=list, max_length=20)
    accommodation_preference: str = Field(default='', max_length=200)
    dietary_preferences: list[str] = Field(default_factory=list, max_length=20)
    budget_style: str = Field(default='', max_length=100)
    typical_per_person_budget: float | None = Field(default=None, ge=0, le=10_000_000)
    travel_pace_preference: str = Field(default='', max_length=100)
    explicitly_saved: list[str] = Field(default_factory=list, max_length=30)
    explicit_preferences: dict[str, str] = Field(default_factory=dict, max_length=30)


class PreferenceUpdate(LongTermPreferenceProfile):
    """仅修改已提供的字段，用户明确提供的文本按追加处理。"""


class AdjustmentRequest(Contract):
    instruction: str = Field(min_length=2, max_length=2000)
    request_id: UUID


class DynamicChange(Contract):
    requirements_patch: dict = Field(default_factory=dict)
    affected_agents: list[Literal['destination', 'transport', 'weather', 'accommodation', 'food', 'budget', 'itinerary', 'route_optimizer']] = Field(min_length=1, max_length=8)
    replan_days: list[int] = Field(default_factory=list, max_length=MAX_TRAVEL_DAYS)
    exclude_existing_attractions: bool = False
    add_attraction_names: list[str] = Field(default_factory=list, max_length=12)
    remove_attraction_names: list[str] = Field(default_factory=list, max_length=12)
    rationale: str = Field(min_length=1, max_length=800)
