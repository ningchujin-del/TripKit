from datetime import date
from typing import Literal
from pydantic import Field, model_validator
from app.agents.state import Contract, MAX_TRAVEL_DAYS

REQUIRED_LABELS = {
    'destination': '旅游目的地',
    'travel_date': '出发日期',
    'travel_days': '旅游天数',
    'traveler_count': '出行人数',
    'budget': '总预算或人均预算',
}


class RequirementExtraction(Contract, allow_inf_nan=True):
    """归一化后的出行意图。缺失事实保留空值，并触发澄清。"""
    destination: str | None = Field(default=None, max_length=100)
    departure_city: str | None = Field(default=None, max_length=100)
    travel_date: date | None = None
    travel_days: int | None = Field(default=None, ge=1, le=MAX_TRAVEL_DAYS)
    traveler_count: int | None = Field(default=None, ge=1, le=20)
    total_budget: float | None = Field(default=None, gt=0, le=200_000_000)
    per_person_budget: float | None = Field(default=None, gt=0, le=10_000_000)
    interests: list[str] = Field(default_factory=list, max_length=12)
    travel_style: str | None = Field(default=None, max_length=80)
    traveler_age_groups: list[str] = Field(default_factory=list, max_length=8)
    physical_intensity: Literal['low', 'moderate', 'high', 'unknown'] = 'unknown'
    transport_preference: str | None = Field(default=None, max_length=200)
    accommodation_preference: str | None = Field(default=None, max_length=200)
    food_preference: list[str] = Field(default_factory=list, max_length=12)
    dietary_constraints: list[str] = Field(default_factory=list, max_length=12)
    special_requirements: list[str] = Field(default_factory=list, max_length=20)
    missing_fields: list[str] = Field(default_factory=list, max_length=8)
    need_clarification: bool = False
    clarification_questions: list[str] = Field(default_factory=list, max_length=8)
    conflicts: list[str] = Field(default_factory=list, max_length=8)
    updated_fields: list[str] = Field(default_factory=list, max_length=16)

    @model_validator(mode='after')
    def normalize_and_detect_gaps(self):
        if self.total_budget is not None and self.per_person_budget is None and self.traveler_count:
            self.per_person_budget = round(self.total_budget / self.traveler_count, 2)
        elif self.per_person_budget is not None and self.total_budget is None and self.traveler_count:
            self.total_budget = round(self.per_person_budget * self.traveler_count, 2)

        conflicts = list(self.conflicts)
        if (self.total_budget is not None and self.per_person_budget is not None
                and self.traveler_count is not None
                and abs(self.total_budget - self.per_person_budget*self.traveler_count) > 0.02):
            conflicts.append('总预算与人均预算乘以出行人数不一致')
        self.conflicts = list(dict.fromkeys(conflicts))[:8]

        missing = [field for field in REQUIRED_LABELS if field != 'budget' and getattr(self, field) is None]
        if self.total_budget is None and self.per_person_budget is None:
            missing.append('budget')
        self.missing_fields = missing

        questions = list(self.clarification_questions)
        for field in missing:
            if not any(REQUIRED_LABELS[field] in question for question in questions):
                questions.append(f'请补充{REQUIRED_LABELS[field]}。')
        if self.conflicts and not questions:
            questions.append('请确认存在矛盾的出行条件后再继续。')
        self.clarification_questions = list(dict.fromkeys(questions))[:8]
        self.need_clarification = bool(self.need_clarification or missing or self.conflicts)
        return self
