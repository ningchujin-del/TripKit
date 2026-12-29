from typing import Literal
from pydantic import Field
from app.agents.state import Contract, MAX_TRAVEL_DAYS


TransportMode = Literal['公交/地铁', '步行', '打车', '自驾', '火车/高铁', '未知']
DataSourceKind = Literal['amap_mcp', 'rail_mcp', 'planning_estimate', 'unknown']


class TransportOption(Contract, allow_inf_nan=True):
    cost_formula: str = Field(default='', max_length=1000)
    transport_mode: TransportMode
    distance: float | None = Field(default=None, ge=0, description='公里')
    duration: int | None = Field(default=None, ge=0, description='分钟')
    estimated_cost: float | None = Field(default=None, ge=0, description='CNY')
    route_description: str = Field(default='', max_length=800)
    source: DataSourceKind = 'unknown'
    distance_source: DataSourceKind = 'unknown'
    duration_source: DataSourceKind = 'unknown'
    cost_source: DataSourceKind = 'unknown'
    fetched_at: str | None = Field(default=None, max_length=60)


class TransportLeg(Contract, allow_inf_nan=True):
    day: int | None = Field(default=None, ge=1, le=MAX_TRAVEL_DAYS)
    scope_signature: str = Field(default='', max_length=64)
    cost_basis: Literal['group', 'per_person'] = 'group'
    cost_formula: str = Field(default='', max_length=1000)
    origin: str = Field(min_length=1, max_length=200)
    destination: str = Field(min_length=1, max_length=200)
    transport_mode: TransportMode
    distance: float | None = Field(default=None, ge=0, description='公里')
    duration: int | None = Field(default=None, ge=0, description='分钟')
    estimated_cost: float | None = Field(default=None, ge=0, description='CNY')
    route_description: str = Field(default='', max_length=1000)
    source: DataSourceKind = 'unknown'
    distance_source: DataSourceKind = 'unknown'
    duration_source: DataSourceKind = 'unknown'
    cost_source: DataSourceKind = 'unknown'
    alternatives: list[TransportOption] = Field(default_factory=list, max_length=8)
    fetched_at: str | None = Field(default=None, max_length=60)
    notes: list[str] = Field(default_factory=list, max_length=12)


class TransportPlanResult(Contract, allow_inf_nan=True):
    request_signature: str = Field(default='', max_length=64)
    destination_city: str = Field(default='', max_length=100)
    legs: list[TransportLeg] = Field(default_factory=list, max_length=100)
    preferred_mode: str = Field(default='', max_length=80)
    selection_reason: str = Field(default='', max_length=500)
    total_distance: float | None = Field(default=None, ge=0, description='公里')
    total_duration: int | None = Field(default=None, ge=0, description='分钟')
    total_estimated_cost: float | None = Field(default=None, ge=0, description='CNY')
    data_notice: str = Field(default='', max_length=1000)


class ModeSelection(Contract):
    selected_modes: list[TransportMode] = Field(default_factory=list, max_length=20)
    rationale: str = Field(default='', max_length=500)
