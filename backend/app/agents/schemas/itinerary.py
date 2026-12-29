from datetime import date
from typing import Literal
from pydantic import Field, model_validator
from app.agents.state import Contract, MAX_TRAVEL_DAYS
from .destination import SourceReference


class DraftDay(Contract):
    day: int = Field(ge=1, le=MAX_TRAVEL_DAYS)
    attraction_ids: list[str] = Field(min_length=0, max_length=6)
    optional_attraction_ids: list[str] = Field(default_factory=list, max_length=4)


class ItineraryDraft(Contract):
    days: list[DraftDay] = Field(min_length=1, max_length=MAX_TRAVEL_DAYS)


class TransportToNext(Contract):
    mode: str = Field(min_length=1, max_length=80)
    estimated_minutes: int | None = Field(default=None, ge=0)
    source: Literal['verified_tool', 'planning_estimate', 'unknown'] = 'unknown'
    notes: str = Field(default='', max_length=300)


class ItineraryActivity(Contract, allow_inf_nan=True):
    date: date
    time_slot: Literal['morning', 'noon', 'afternoon', 'evening']
    start_time: str = Field(pattern=r'^([01]\d|2[0-3]):[0-5]\d$')
    end_time: str = Field(pattern=r'^([01]\d|2[0-3]):[0-5]\d$')
    activity_name: str = Field(min_length=1, max_length=120)
    activity_type: Literal['attraction', 'meal', 'rest', 'transport']
    attraction_id: str | None = Field(default=None, max_length=50)
    is_optional: bool = False
    location: str = Field(default='', max_length=300)
    description: str = Field(default='', max_length=1000)
    estimated_duration: int = Field(ge=5, le=720, description='分钟')
    estimated_duration_source: Literal['verified_record', 'model_estimate', 'system_default'] = 'system_default'
    estimated_cost: float | None = Field(default=None, ge=0)
    estimated_cost_source: Literal['verified_reference', 'estimate', 'unknown'] = 'unknown'
    source: list[SourceReference] = Field(default_factory=list, max_length=12)
    transport_to_next: TransportToNext | None = None
    notes: str = Field(default='', max_length=500)

    @model_validator(mode='after')
    def validate_interval(self):
        start = int(self.start_time[:2])*60 + int(self.start_time[3:])
        end = int(self.end_time[:2])*60 + int(self.end_time[3:])
        if end <= start or end-start != self.estimated_duration:
            raise ValueError('活动时间必须递增，且与活动时长一致')
        return self


class ItineraryDay(Contract, allow_inf_nan=True):
    day: int = Field(ge=1, le=MAX_TRAVEL_DAYS)
    date: date
    intensity: Literal['relaxed', 'balanced', 'packed']
    activities: list[ItineraryActivity] = Field(min_length=1, max_length=20)
    free_day: bool = False
    attraction_count: int = Field(ge=0, le=6)
    estimated_known_cost: float = Field(ge=0)
    warnings: list[str] = Field(default_factory=list, max_length=20)


class ItineraryPlanResult(Contract, allow_inf_nan=True):
    destination: str = Field(min_length=1, max_length=100)
    start_date: date
    travel_days: int = Field(ge=1, le=MAX_TRAVEL_DAYS)
    days: list[ItineraryDay] = Field(min_length=1, max_length=MAX_TRAVEL_DAYS)
    estimated_known_cost: float = Field(ge=0)
    cost_note: str = Field(default='', max_length=500)
    replanned_days: list[int] = Field(default_factory=list, max_length=MAX_TRAVEL_DAYS)
    preserved_days: list[int] = Field(default_factory=list, max_length=MAX_TRAVEL_DAYS)
    revisions: int = Field(ge=0, le=10)
    planning_method: Literal['llm_validated', 'program_repaired'] = 'llm_validated'
    repair_history: list[dict] = Field(default_factory=list, max_length=11)

    @model_validator(mode='after')
    def full_date_coverage(self):
        expected = list(range(1, self.travel_days+1))
        if sorted(day.day for day in self.days) != expected:
            raise ValueError('行程必须每天覆盖一次，不能重复或缺天')
        return self
