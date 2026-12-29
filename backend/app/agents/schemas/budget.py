from datetime import date
from typing import Literal
from pydantic import Field
from app.agents.state import Contract, MAX_TRAVEL_DAYS


CostSource = Literal['verified_reference', 'estimate', 'mixed', 'unknown']


class BudgetEvidence(Contract, allow_inf_nan=True):
    provider: str
    label: str
    tool: str = ''
    record_id: str = ''
    field: str
    quoted_amount: float | None = Field(default=None, ge=0)
    fetched_at: str | None = None
    url: str | None = None
    citation_id: str | None = None
    note: str = ''


class BudgetLineItem(Contract, allow_inf_nan=True):
    id: str
    category: Literal['hotel', 'food', 'ticket', 'transport', 'other']
    day: int = Field(ge=1, le=MAX_TRAVEL_DAYS)
    date: date
    item_name: str
    amount: float | None = Field(default=None, ge=0, description='团队金额 CNY；未知为 null')
    source: CostSource = 'unknown'
    included_in_total: bool
    formula: str
    evidence: list[BudgetEvidence] = Field(default_factory=list)
    notice: str = ''


class CostBreakdown(Contract, allow_inf_nan=True):
    amount: float = Field(ge=0, description='团队总额 CNY')
    per_person: float = Field(ge=0, description='人均总额 CNY')
    source: CostSource = 'unknown'
    notes: list[str] = Field(default_factory=list, max_length=20)
    line_item_ids: list[str] = Field(default_factory=list)


class DailyBudget(Contract, allow_inf_nan=True):
    day: int = Field(ge=1, le=MAX_TRAVEL_DAYS)
    date: date
    transport_cost: CostBreakdown
    hotel_cost: CostBreakdown
    ticket_cost: CostBreakdown
    food_cost: CostBreakdown
    other_cost: CostBreakdown
    estimated_total_cost: float = Field(ge=0, description='团队总额 CNY')
    per_person_cost: float = Field(ge=0, description='人均 CNY')


class BudgetPlanResult(Contract, allow_inf_nan=True):
    total_budget: float = Field(ge=0, description='团队总预算 CNY')
    estimated_total_cost: float = Field(ge=0, description='团队总预估费用 CNY')
    per_person_cost: float = Field(ge=0, description='人均预估费用 CNY')
    transport_cost: CostBreakdown
    hotel_cost: CostBreakdown
    ticket_cost: CostBreakdown
    food_cost: CostBreakdown
    other_cost: CostBreakdown
    remaining_budget: float = Field(description='剩余预算 CNY；可为负数')
    is_over_budget: bool
    optimization_suggestions: list[str] = Field(default_factory=list, max_length=20)
    daily_costs: list[DailyBudget] = Field(default_factory=list, max_length=MAX_TRAVEL_DAYS)
    budget_revision: int = Field(default=0, ge=0, le=12)
    calculation_notes: list[str] = Field(default_factory=list, max_length=30)
    advice_status: Literal['generated', 'fallback'] = 'generated'
    advice_notice: str | None = Field(default=None, max_length=300)
    line_items: list[BudgetLineItem] = Field(default_factory=list)


class BudgetAdvice(Contract):
    optimization_suggestions: list[str] = Field(default_factory=list, max_length=20)
    priority_notes: list[str] = Field(default_factory=list, max_length=12)
