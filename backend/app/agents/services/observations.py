"""记录证据和决策，持久化内容排除提示词、密钥与工具原始数据。"""
from contextvars import ContextVar
from datetime import UTC, datetime
from typing import Literal

from pydantic import BaseModel, Field


tool_observations = ContextVar('tripkit_tool_observations', default=None)


class DecisionRecord(BaseModel):
    decision: Literal['accept', 'retry', 'switch_tool', 'repair', 'clarify', 'degrade', 'stop', 'reuse', 'skip']
    reason: str
    evidence: list[dict] = Field(default_factory=list)
    scope: dict = Field(default_factory=dict)
    next_step: str


def record_tool(tool, status, *, source=None, fetched_at=None, code=None, references=()):
    collection = tool_observations.get()
    if collection is not None:
        collection.append({'tool': tool, 'status': status, 'code': code, 'source': source or tool,
                           'fetched_at': fetched_at, 'references': list(references)[:12]})


def evidence_is_current(fetched_at, ttl_seconds, *, now=None):
    try:
        stamp = datetime.fromisoformat(fetched_at)
        age = ((now or datetime.now(UTC))-stamp).total_seconds()
    except (TypeError, ValueError):
        return False
    return 0 <= age < ttl_seconds
