from typing import Literal
from uuid import UUID
from pydantic import Field
from app.agents.state import Contract


class CollectionRequest(Contract):
    instruction: str = Field(min_length=2,max_length=2000)
    max_attractions: int = Field(default=5,ge=1,le=10)
    request_id: UUID


class CollectionPlan(Contract):
    requested_city: str = Field(max_length=100)
    keywords: list[str] = Field(min_length=1,max_length=3)
    providers: list[Literal['amap','web_search','douyin','crawler']] = Field(min_length=1,max_length=4)
    amount: int = Field(ge=1,le=10)
    rationale: str = Field(max_length=600)


class CollectedFields(Contract):
    description_quote: str = Field(default='',max_length=1800)
    opening_hours_quote: str = Field(default='',max_length=300)
    contact_phone_quote: str = Field(default='',max_length=50)
    ticket_price: float | None = Field(default=None,ge=0,le=1000000)
    ticket_quote: str = Field(default='',max_length=160)
