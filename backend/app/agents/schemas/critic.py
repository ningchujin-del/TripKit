from pydantic import Field
from app.agents.state import Contract, Issue


class CriticAssessment(Contract):
    """模型语义审核结构，确定性规则的评分在此之后应用。"""
    requirement_score: int = Field(default=100, ge=0, le=100)
    budget_score: int = Field(default=100, ge=0, le=100)
    time_score: int = Field(default=100, ge=0, le=100)
    route_score: int = Field(default=100, ge=0, le=100)
    information_score: int = Field(default=100, ge=0, le=100)
    issues: list[Issue] = Field(default_factory=list, max_length=20)
    suggestions: list[str] = Field(default_factory=list, max_length=20)


class CriticInput(Contract, extra='allow'):
    requirements: dict
