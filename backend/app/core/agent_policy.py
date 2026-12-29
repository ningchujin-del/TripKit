"""Validated planning policy supplied to each graph run."""
from contextvars import ContextVar
from typing import Annotated, Literal
from pydantic import BaseModel, ConfigDict, Field, model_validator


class Policy(BaseModel, frozen=True):
    model_config = ConfigDict(extra='forbid')


class FoodPolicy(Policy):
    search_radius_m: int = Field(default=5000, gt=0, le=50000)
    search_timeout: float = Field(default=26, gt=0, le=120)
    lookup_timeout: float = Field(default=10, gt=0, le=60)
    max_lookups: int = Field(default=42, ge=1, le=42)
    max_location_attempts: int = Field(default=2, ge=1, le=2)
    concurrency: int = Field(default=4, ge=1, le=12)
    max_candidates: int = Field(default=4, ge=1, le=20)
    evidence_ttl_seconds: int = Field(default=1800, gt=0, le=86400)


class RouteWeights(Policy):
    distance_weight: float = Field(ge=0, le=1)
    time_weight: float = Field(ge=0, le=1)
    comfort_weight: float = Field(ge=0, le=1)
    interest_weight: float = Field(ge=0, le=1)

    @model_validator(mode='after')
    def weights_sum(self):
        if abs(sum(self.model_dump().values())-1) > .000001:
            raise ValueError('路线权重合计必须为 1')
        return self


class RoutePolicy(Policy):
    min_main_stops: int = Field(default=2, ge=1, le=3)
    target_main_stops: int = Field(default=3, ge=1, le=6)
    max_transit_minutes: int = Field(default=45, ge=5, le=240)
    transfer_buffer_minutes: int = Field(default=15, ge=0, le=120)
    screening_speed_kmh: float = Field(default=20, gt=0, le=150)
    screening_detour_factor: float = Field(default=1.3, ge=1, le=5)
    candidate_limit: int = Field(default=30, ge=6, le=30)
    fallback_transfer_minutes: int = Field(default=30, ge=5, le=180)
    exact_optimization_stop_limit: int = Field(default=9, ge=2, le=10)
    max_reordering_attempts: int = Field(default=720, ge=1, le=5000)
    balanced: RouteWeights = Field(default_factory=lambda: RouteWeights(
        distance_weight=.35, time_weight=.35, comfort_weight=.2, interest_weight=.1))
    budget: RouteWeights = Field(default_factory=lambda: RouteWeights(
        distance_weight=.25, time_weight=.25, comfort_weight=.15, interest_weight=.35))
    time: RouteWeights = Field(default_factory=lambda: RouteWeights(
        distance_weight=.25, time_weight=.55, comfort_weight=.10, interest_weight=.10))
    comfort: RouteWeights = Field(default_factory=lambda: RouteWeights(
        distance_weight=.25, time_weight=.25, comfort_weight=.40, interest_weight=.10))

    @model_validator(mode='after')
    def validate_stop_limits(self):
        if self.min_main_stops > self.target_main_stops:
            raise ValueError('主景点上限不能小于下限')
        return self


class CostPolicy(Policy):
    contingency_ratio: float = Field(default=.1, ge=0, le=1)
    unqueried_meal_budget_ratio: float = Field(default=.15, ge=0, le=1)
    unqueried_meal_min_cny: float = Field(default=40, ge=0, le=100000)
    unqueried_meal_max_cny: float = Field(default=100, ge=0, le=100000)
    assumed_guests_per_room: int = Field(default=2, ge=1, le=20)
    lodging_budget_ratio: float = Field(default=.25, ge=0, le=1)
    lodging_min_cny: float = Field(default=80, ge=0, le=100000)
    lodging_max_cny: float = Field(default=300, ge=0, le=100000)
    public_fare_base_cny: float = Field(default=2, ge=0)
    public_fare_cap_cny: float = Field(default=12, ge=0)
    public_fare_base_km: float = Field(default=4, ge=0)
    public_fare_per_km: float = Field(default=.4, ge=0)
    taxi_base_cny: float = Field(default=11, ge=0)
    taxi_base_km: float = Field(default=3, ge=0)
    taxi_per_km: float = Field(default=2.4, ge=0)
    driving_per_km: float = Field(default=.8, ge=0)
    local_transit_day_cny: float | None = Field(default=None, ge=0, le=100000)
    @model_validator(mode='after')
    def validate_cost_bounds(self):
        if self.unqueried_meal_min_cny > self.unqueried_meal_max_cny:
            raise ValueError('餐费估算上限不能低于下限')
        if self.lodging_min_cny > self.lodging_max_cny or self.public_fare_base_cny > self.public_fare_cap_cny:
            raise ValueError('住宿或公共交通估算上限不能低于下限')
        return self

    def unqueried_food_estimate(self, requirements):
        days = requirements['days']
        per_day = requirements['budget']/days*self.unqueried_meal_budget_ratio
        return round(min(self.unqueried_meal_max_cny, max(self.unqueried_meal_min_cny, per_day))*days, 2)

    def unquoted_lodging_rate(self, per_person_budget):
        return min(self.lodging_max_cny, max(self.lodging_min_cny, per_person_budget*self.lodging_budget_ratio))


Seconds = Annotated[float, Field(gt=0, le=180)]


class WeatherRiskPolicy(Policy):
    rain_probability: float = Field(default=60, ge=0, le=100)
    heat_advisory: float = Field(default=35, ge=-90, le=65)
    heat_severe: float = Field(default=40, ge=-90, le=65)
    cold_advisory: float = Field(default=0, ge=-90, le=65)
    cold_severe: float = Field(default=-10, ge=-90, le=65)
    wind_advisory: float = Field(default=39, ge=0, le=500)
    wind_severe: float = Field(default=62, ge=0, le=500)

    @model_validator(mode='after')
    def severity_order(self):
        if not (self.cold_severe <= self.cold_advisory < self.heat_advisory <= self.heat_severe
                and self.wind_advisory <= self.wind_severe):
            raise ValueError('天气风险的提醒与严重阈值顺序无效')
        return self


class ExecutionPolicy(Policy):
    node_timeouts: dict[str, Seconds] = Field(default_factory=lambda: {
        'knowledge': 70, 'planner': 35, 'weather': 35, 'weather_refresh': 35, 'food': 35,
        'accommodation': 45, 'transport': 45, 'route_transport_initial': 35, 'route_transport': 35,
        'event_monitor': 25, 'destination': 75, 'reviewer': 50, 'itinerary': 60,
        'route_optimizer': 45, 'writer': 60})
    default_node_timeout: Seconds = 45
    knowledge_attempts: int = Field(default=2, ge=1, le=3)
    knowledge_supplement_timeout: Seconds = 12
    destination_ranking_timeout: Seconds = 18
    hotel_quote_ttl_seconds: int = Field(default=1800, gt=0, le=86400)
    route_quote_ttl_seconds: int = Field(default=1800, gt=0, le=86400)
    weather_ttl_seconds: int = Field(default=86400, gt=0, le=172800)
    scenic_evidence_ttl_seconds: int = Field(default=86400, gt=0, le=172800)
    specialist_timeout_seconds: int = Field(default=220, ge=1, le=600)
    weather_risk: WeatherRiskPolicy = Field(default_factory=WeatherRiskPolicy)


class CollectionPolicy(Policy):
    audience: str = Field(default='', max_length=200)
    providers: tuple[Literal['amap', 'web_search', 'douyin', 'crawler'], ...] = (
        'web_search', 'douyin', 'amap', 'crawler')
    max_discovery_rounds: int = Field(default=4, ge=1, le=8)
    source_timeout: Seconds = 35
    enrich_timeout: Seconds = 65
    concurrency: int = Field(default=2, ge=1, le=6)
    candidate_slack: int = Field(default=5, ge=0, le=10)
    max_unrequested_nature_share: float | None = Field(default=.5, ge=0, le=1)
    total_timeout: int = Field(default=240, ge=15, le=600)

    @model_validator(mode='after')
    def provider_order(self):
        if not self.providers or len(set(self.providers)) != len(self.providers):
            raise ValueError('采集来源必须非空且不能重复')
        return self


route_policy = ContextVar('tripkit_route_policy', default=RoutePolicy())
cost_policy = ContextVar('tripkit_cost_policy', default=CostPolicy())
execution_policy = ContextVar('tripkit_execution_policy', default=ExecutionPolicy())
