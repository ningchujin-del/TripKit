"""Long-term Agent memory is separate from editable account profile settings."""
from datetime import datetime
from sqlalchemy import JSON, DateTime, ForeignKey, String, func
from sqlalchemy.orm import Mapped, mapped_column
from app.db.session import Base


class AgentPreferenceMemory(Base):
    __tablename__ = 'agent_preference_memories'

    user_id: Mapped[int] = mapped_column(ForeignKey('users.id', ondelete='CASCADE'), primary_key=True)
    profile: Mapped[dict] = mapped_column(JSON, default=dict)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True),
        server_default=func.now(), onupdate=func.now())


class TravelSpecialistMemory(Base):
    """由所属运行提供用户和会话边界，每个子智能体保存独立快照。"""

    __tablename__ = 'travel_specialist_memories'

    run_id: Mapped[int] = mapped_column(ForeignKey('agent_runs.id', ondelete='CASCADE'), primary_key=True)
    specialist: Mapped[str] = mapped_column(String(24), primary_key=True)
    snapshot: Mapped[dict] = mapped_column(JSON)
