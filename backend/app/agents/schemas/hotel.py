from datetime import datetime
from typing import Literal
from pydantic import Field
from app.agents.state import Contract


class HotelSelection(Contract):
    ranked_hotel_ids: list[str] = Field(default_factory=list, max_length=20)
    advantages: dict[str, list[str]] = Field(default_factory=dict)
    disadvantages: dict[str, list[str]] = Field(default_factory=dict)
    rationale: str = Field(default='', max_length=800)


class HotelRecommendation(Contract, allow_inf_nan=True):
    hotel_id: str = Field(min_length=1, max_length=80)
    hotel_name: str = Field(min_length=1, max_length=200)
    location: str = Field(default='', max_length=400)
    price_per_night: float | None = Field(default=None, ge=0, description='套餐折算的每间房每晚参考价，CNY')
    price_type: Literal['package_reference_equivalent', 'unknown'] = 'unknown'
    package_price: float | None = Field(default=None, ge=0)
    package_nights: int | None = Field(default=None, ge=1, le=30)
    stay_estimate: dict | None = None
    distance_to_attractions: dict[str, float | None] = Field(default_factory=dict, description='公里；坐标直线距离')
    transport_accessibility: str = Field(default='未知', max_length=500)
    transport_accessibility_source: Literal['amap_mcp', 'planning_estimate', 'unknown'] = 'unknown'
    advantages: list[str] = Field(default_factory=list, max_length=10)
    disadvantages: list[str] = Field(default_factory=list, max_length=10)
    lodging_tier: Literal['经济型参考', '舒适型参考', '高档型参考', '未分类'] = '未分类'
    lodging_tier_basis: str = Field(default='', max_length=300)
    source: str = Field(min_length=1, max_length=80)
    fetched_at: datetime | None = None
    inventory_status: Literal['unknown'] = 'unknown'
    bookable: Literal[False] = False
    notes: list[str] = Field(default_factory=list, max_length=12)


class HotelPlanResult(Contract, allow_inf_nan=True):
    destination: str
    status: Literal['available', 'partial', 'unavailable']
    hotel_name: str = Field(default='', max_length=200)
    location: str = Field(default='', max_length=400)
    price_per_night: float | None = Field(default=None, ge=0)
    distance_to_attractions: dict[str, float | None] = Field(default_factory=dict)
    transport_accessibility: str = Field(default='未知', max_length=500)
    advantages: list[str] = Field(default_factory=list, max_length=12)
    disadvantages: list[str] = Field(default_factory=list, max_length=12)
    source: str = Field(default='unknown', max_length=80)
    recommendations: list[HotelRecommendation] = Field(default_factory=list, max_length=20)
    selected_hotel_id: str = Field(default='', max_length=80)
    stay_estimate: dict | None = None
    inventory_notice: str = '实时库存未查询；房态及能否预订均未知。'
    data_notice: str = Field(default='', max_length=1000)

