"""天气事实与程序建议，预报与实时观测分别处理。"""
from datetime import datetime
from typing import Literal
from pydantic import Field
from app.agents.state import Contract, MAX_TRAVEL_DAYS


class WeatherRisk(Contract):
    code: Literal['rain', 'thunderstorm', 'heat', 'cold', 'wind']
    severity: Literal['advisory', 'severe']
    reason: str


class DailyWeatherAdvice(Contract):
    date: str
    data_type: Literal['forecast', 'observation', 'unknown'] = 'unknown'
    source: str = 'unknown'
    fetched_at: datetime
    source_updated_at: datetime | None = None
    risks: list[WeatherRisk] = Field(default_factory=list)
    activity_preference: Literal['indoor', 'outdoor', 'flexible', 'unknown'] = 'unknown'
    notice: str


class AttractionWeatherSuitability(Contract):
    date: str
    attraction_id: str
    suitability: Literal['suitable_with_caution', 'prefer_alternative', 'avoid', 'unknown']
    reason: str


class WeatherAnalysis(Contract):
    days: list[DailyWeatherAdvice] = Field(default_factory=list, max_length=MAX_TRAVEL_DAYS)
    attraction_suitability: list[AttractionWeatherSuitability] = Field(default_factory=list)
    notice: str = '预报与风险分析仅供规划参考，不等同于官方预警或景区开放承诺。'
