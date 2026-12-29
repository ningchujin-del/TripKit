from datetime import datetime
from typing import Literal
from pydantic import Field
from app.agents.state import Contract


class SelectionRecommendation(Contract):
    attraction_id: str = Field(min_length=1, max_length=50)
    recommendation_reason: str = Field(default='', max_length=300)
    estimated_duration_minutes: int | None = Field(default=None, ge=15, le=720)
    estimated_suitable_for: list[str] = Field(default_factory=list, max_length=12)


class DestinationSelection(Contract):
    selected_attraction_ids: list[str] = Field(default_factory=list, max_length=30)
    recommendations: list[SelectionRecommendation] = Field(default_factory=list, max_length=30)
    rationale: str = Field(default='', max_length=500)


class LocationInfo(Contract, allow_inf_nan=True):
    address: str = Field(default='', max_length=300)
    district: str = Field(default='', max_length=100)
    region: str = Field(default='', max_length=100)
    adcode: str = Field(default='', max_length=12)
    business_area: str = Field(default='', max_length=100)
    longitude: float | None = None
    latitude: float | None = None
    coordinate_system: str | None = None
    source_type: Literal['pgvector', 'amap_mcp', 'unknown'] = 'unknown'


class SourceReference(Contract):
    source_type: Literal['pgvector', 'amap_mcp', 'verified_search', 'unknown']
    title: str = Field(default='', max_length=200)
    citation: str = Field(default='', max_length=100)
    url: str | None = Field(default=None, max_length=1000)
    verified_at: datetime | None = None
    freshness: Literal['realtime', 'historical', 'unknown'] = 'unknown'


class AttractionResearchItem(Contract, allow_inf_nan=True):
    attraction_id: str = Field(min_length=1, max_length=50)
    attraction_name: str = Field(min_length=1, max_length=100)
    description: str | None = Field(default=None, max_length=2000)
    description_origin: Literal['verified_record', 'model_generated', 'unknown'] = 'unknown'
    category: str | None = Field(default=None, max_length=80)
    is_main_candidate: bool = True
    poi_id: str = Field(default='', max_length=100)
    indoor: bool | None = None
    indoor_source: Literal['verified_record', 'unknown'] = 'unknown'
    location: LocationInfo = Field(default_factory=LocationInfo)
    ticket_price: float | None = Field(default=None, ge=0)
    ticket_price_status: Literal['verified_reference', 'estimate', 'unknown'] = 'unknown'
    opening_hours: str | None = Field(default=None, max_length=300)
    opening_hours_status: Literal['verified_record', 'unknown'] = 'unknown'
    recommended_duration: int | None = Field(default=None, ge=15, le=720, description='推荐游览时长，单位分钟')
    recommended_duration_origin: Literal['verified_record', 'model_estimate', 'unknown'] = 'unknown'
    suitable_for: list[str] = Field(default_factory=list, max_length=12)
    suitable_for_origin: Literal['verified_record', 'model_estimate', 'unknown'] = 'unknown'
    popularity: str | None = Field(default=None, max_length=100)
    popularity_status: Literal['verified_metric', 'unknown'] = 'unknown'
    recommendation_score: float = Field(ge=0, le=100)
    recommendation_reasons: list[str] = Field(default_factory=list, max_length=8)
    seasonal_suitability: Literal['verified_suitable', 'verified_unsuitable', 'unverified'] = 'unverified'
    source: list[SourceReference] = Field(default_factory=list, max_length=12)
    last_updated: datetime | None = None


class DestinationResearchResult(Contract):
    destination: str
    status: Literal['ready', 'partial', 'unavailable']
    attractions: list[AttractionResearchItem] = Field(default_factory=list, max_length=30)
    unavailable_fields: list[str] = Field(default_factory=list, max_length=20)
    data_notice: str = Field(default='', max_length=1000)
    selected_by_agent: list[str] = Field(default_factory=list, max_length=30)
