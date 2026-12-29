from datetime import date
from typing import Literal
from pydantic import Field
from app.agents.state import Contract, MAX_TRAVEL_DAYS


class GuideGeneratorInput(Contract):
    travel_state: dict
    audited_guide: dict


class GuideBasicInfo(Contract, allow_inf_nan=True):
    destination: str = Field(min_length=1, max_length=100)
    departure_date: date
    return_date: date
    travel_days: int = Field(ge=1, le=MAX_TRAVEL_DAYS)
    traveler_count: int = Field(ge=1, le=20)
    departure_city: str | None = Field(default=None, max_length=100)
    per_person_budget: float = Field(ge=0)
    total_budget: float = Field(ge=0)
    currency: Literal['CNY'] = 'CNY'


class GuideAttraction(Contract, allow_inf_nan=True):
    attraction_id: str
    name: str
    category: str | None = None
    description: str | None = None
    address: str | None = None
    longitude: float | None = None
    latitude: float | None = None
    coordinate_source: Literal['pgvector', 'amap_mcp', 'unknown'] = 'unknown'
    ticket_price_per_person: float | None = Field(default=None, ge=0)
    ticket_price_status: Literal['verified_reference', 'estimate', 'unknown'] = 'unknown'
    opening_hours: str | None = None
    opening_hours_status: Literal['verified_record', 'unknown'] = 'unknown'
    recommended_duration_minutes: int | None = Field(default=None, ge=1)
    citations: list[str] = Field(default_factory=list, max_length=20)
    image_url: str | None = None
    image_source: str | None = None
    image_kind: str | None = None
    source_url: str | None = None


class GuideTimelineItem(Contract, allow_inf_nan=True):
    attraction_id: str | None = None
    is_optional: bool = False
    start_time: str | None = None
    end_time: str | None = None
    title: str
    activity_type: str = 'activity'
    location: str | None = None
    duration_minutes: int | None = Field(default=None, ge=0)
    estimated_cost_per_person: float | None = Field(default=None, ge=0)
    cost_status: Literal['verified_reference', 'estimate', 'unknown'] = 'unknown'
    transport_to_next: str | None = None
    notes: list[str] = Field(default_factory=list)
    citations: list[str] = Field(default_factory=list)


class GuideMeal(Contract, allow_inf_nan=True):
    meal_type: str
    query_status: str = 'unknown'
    cost_status: str = 'unknown'
    fetched_at: str | None = None
    restaurant_name: str | None = None
    food_type: str | None = None
    dishes: list[str] = Field(default_factory=list)
    average_cost_per_person: float | None = Field(default=None, ge=0)
    location: str | None = None
    source: str = 'unknown'
    notice: str | None = None


class GuideDay(Contract, allow_inf_nan=True):
    day: int = Field(ge=1, le=MAX_TRAVEL_DAYS)
    date: date
    title: str
    area_labels: list[str] = Field(default_factory=list, max_length=6)
    timeline: list[GuideTimelineItem] = Field(default_factory=list, max_length=40)
    meals: list[GuideMeal] = Field(default_factory=list, max_length=3)
    expected_cost_per_person: float = Field(ge=0)
    expected_cost_total: float = Field(ge=0)
    weather: dict
    cost_notice: str | None = None


class GuideAccommodation(Contract, allow_inf_nan=True):
    hotel_name: str | None = None
    location: str | None = None
    price_per_night: float | None = Field(default=None, ge=0)
    package_price: float | None = Field(default=None, ge=0)
    package_nights: int | None = Field(default=None, ge=1)
    price_basis: Literal['per_room_reference', 'per_person_estimate', 'unknown'] = 'unknown'
    source: str = 'unknown'
    advantages: list[str] = Field(default_factory=list)
    disadvantages: list[str] = Field(default_factory=list)
    notice: str = '房态、房型和可预订性未经确认。'


class GuideBackupOption(Contract):
    name: str
    category: str | None = None
    description: str | None = None
    citations: list[str] = Field(default_factory=list)
    status: Literal['researched_candidate_not_scheduled', 'unavailable']
    notice: str


class GuideNotice(Contract):
    text: str
    source_type: Literal['critic', 'agent_result', 'general_guidance', 'unknown'] = 'agent_result'


class FinalTravelGuide(Contract):
    """从已审核的 TravelState 组装的最终攻略，可序列化为 JSON。"""
    schema_version: Literal['1.0'] = '1.0'
    title: str = Field(min_length=1, max_length=80)
    summary: str = Field(min_length=1, max_length=600)
    article: str = Field(default='', max_length=50000)
    recommendation: dict = Field(default_factory=dict)
    media: dict = Field(default_factory=dict)
    basic_info: GuideBasicInfo
    route_overview: list[str] = Field(default_factory=list, max_length=40)
    attractions: list[GuideAttraction] = Field(default_factory=list, max_length=100)
    daily_itinerary: list[GuideDay] = Field(min_length=1, max_length=MAX_TRAVEL_DAYS)
    transport_plan: dict
    rail_plan: dict = Field(default_factory=dict)
    accommodations: list[GuideAccommodation] = Field(default_factory=list, max_length=20)
    food_recommendations: dict
    budget_breakdown: dict
    travel_tips: list[GuideNotice] = Field(default_factory=list, max_length=30)
    packing_checklist: list[GuideNotice] = Field(default_factory=list, max_length=30)
    backup_options: list[GuideBackupOption] = Field(default_factory=list, max_length=30)
    critic_assessment: dict
    weather_analysis: dict = Field(default_factory=dict)
    event_monitor: dict = Field(default_factory=dict)
    sources: list[dict] = Field(default_factory=list, max_length=100)
    unknown_information: list[str] = Field(default_factory=list, max_length=50)
    warnings: list[str] = Field(default_factory=list, max_length=50)
    degraded: list[str] = Field(default_factory=list, max_length=30)
