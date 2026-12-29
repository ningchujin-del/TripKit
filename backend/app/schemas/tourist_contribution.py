from datetime import date
from typing import Literal
from pydantic import Field, field_validator
from app.schemas.access import Input


class FoodContributionInput(Input):
    day: int | None = Field(default=None, ge=1, le=14)
    meal_type: Literal['breakfast','lunch','dinner','snack'] = 'lunch'
    restaurant_name: str = Field(min_length=1, max_length=150)
    dishes: list[str] = Field(default_factory=list, max_length=12)
    average_cost: float | None = Field(default=None, ge=0, le=100000, allow_inf_nan=False)
    address: str = Field(default='', max_length=300)
    notes: str = Field(default='', max_length=2000)
    visited_on: date | None = None

    @field_validator('dishes')
    @classmethod
    def dishes_length(cls, values):
        if any(not 1 <= len(v.strip()) <= 100 for v in values):
            raise ValueError('每道菜名需为1至100字')
        return list(dict.fromkeys(v.strip() for v in values))

    @field_validator('visited_on')
    @classmethod
    def past_visit(cls, value):
        if value and value > date.today():
            raise ValueError('用餐日期不能晚于今天')
        return value


class ContributionDecision(Input):
    decision: Literal['approved','rejected']
    note: str = Field(default='', max_length=1000)
