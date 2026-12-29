from typing import Literal
from pydantic import Field
from app.agents.state import Contract, MAX_TRAVEL_DAYS


class OptimizationPreference(Contract, allow_inf_nan=True):
    primary_objective: Literal['balanced', 'distance', 'time', 'comfort', 'budget'] = 'balanced'
    distance_weight: float = Field(default=.35, ge=0, le=1)
    time_weight: float = Field(default=.35, ge=0, le=1)
    comfort_weight: float = Field(default=.2, ge=0, le=1)
    interest_weight: float = Field(default=.1, ge=0, le=1)
    rationale: str = Field(default='', max_length=600)


class RouteObjectiveChoice(Contract):
    objective: Literal['balanced', 'time', 'comfort', 'budget']


class DailyRouteComparison(Contract, allow_inf_nan=True):
    day: int = Field(ge=1, le=MAX_TRAVEL_DAYS)
    before_attraction_ids: list[str] = Field(default_factory=list, max_length=12)
    after_attraction_ids: list[str] = Field(default_factory=list, max_length=12)
    before_distance_km: float | None = Field(default=None, ge=0)
    after_distance_km: float | None = Field(default=None, ge=0)
    before_travel_minutes: int | None = Field(default=None, ge=0)
    after_travel_minutes: int | None = Field(default=None, ge=0)
    distance_source: Literal['amap_mcp', 'mixed', 'planning_estimate', 'unknown'] = 'unknown'
    time_source: Literal['amap_mcp', 'mixed', 'planning_estimate', 'unknown'] = 'unknown'
    feasible: bool = True
    reason: str = Field(default='', max_length=800)
