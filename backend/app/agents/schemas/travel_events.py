from datetime import datetime
from typing import Literal
from uuid import UUID
from pydantic import Field, field_validator, model_validator
from app.agents.state import Contract, MAX_TRAVEL_DAYS


class RouteEventTarget(Contract):
    origin: str = Field(min_length=1, max_length=200)
    destination: str = Field(min_length=1, max_length=200)
    transport_modes: list[str] = Field(default_factory=list, max_length=8)


class TravelEvent(Contract):
    event_id: str = Field(min_length=1, max_length=160)
    kind: Literal['scenic_closure', 'transport_disruption', 'weather_alert']
    region: str = Field(min_length=1, max_length=100)
    title: str = Field(min_length=1, max_length=200)
    detail: str = Field(default='', max_length=2000)
    severity: Literal['advisory', 'severe'] = 'advisory'
    data_type: Literal['official_notice', 'observation', 'forecast']
    publisher: str = Field(min_length=1, max_length=200)
    source_url: str = Field(min_length=1, max_length=2000)
    issued_at: datetime
    updated_at: datetime
    effective_from: datetime
    effective_to: datetime
    attraction_ids: list[str] = Field(default_factory=list, max_length=100)
    routes: list[RouteEventTarget] = Field(default_factory=list, max_length=100)
    whole_region: bool = False
    status: Literal['active', 'cancelled'] = 'active'

    @field_validator('issued_at', 'updated_at', 'effective_from', 'effective_to')
    @classmethod
    def aware_datetime(cls, value):
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError('事件时间必须包含时区')
        return value

    @model_validator(mode='after')
    def valid_interval(self):
        if self.effective_to <= self.effective_from or self.updated_at < self.issued_at:
            raise ValueError('事件时间范围或更新时间无效')
        if self.data_type == 'forecast' and self.kind != 'weather_alert':
            raise ValueError('预测不能被当作已确认的景点关闭或交通中断')
        if self.whole_region and self.kind != 'weather_alert':
            raise ValueError('景区/交通事件必须指定目标，不能扩大为全市关闭')
        if self.kind == 'scenic_closure' and not self.attraction_ids:
            raise ValueError('关闭公告需要景点编号')
        if self.kind == 'transport_disruption' and not self.routes:
            raise ValueError('交通中断需要明确路段和交通方式')
        if self.kind == 'weather_alert' and not self.whole_region and not self.attraction_ids:
            raise ValueError('天气预警需要明确影响范围')
        return self


class EventFeedResult(Contract):
    status: Literal['available', 'partial', 'unavailable', 'not_configured']
    checked_at: datetime
    events: list[TravelEvent] = Field(default_factory=list, max_length=500)
    sources: list[dict] = Field(default_factory=list)
    notice: str


class EventImpact(Contract):
    event_id: str
    kind: str
    day: int = Field(ge=1, le=MAX_TRAVEL_DAYS)
    attraction_ids: list[str] = Field(default_factory=list)
    route: RouteEventTarget | None = None
    requires_replan: bool
    reason: str


class EventMonitorResult(Contract):
    status: Literal['available', 'partial', 'unavailable', 'not_configured']
    checked_at: datetime
    events: list[TravelEvent] = Field(default_factory=list)
    impacts: list[EventImpact] = Field(default_factory=list)
    affected_days: list[int] = Field(default_factory=list)
    needs_replan: bool = False
    retry_agents: list[str] = Field(default_factory=list)
    sources: list[dict] = Field(default_factory=list)
    notice: str


class MonitorRequest(Contract):
    request_id: UUID
