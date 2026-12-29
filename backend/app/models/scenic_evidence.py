"""Immutable external POI snapshots; never masquerade as administrator records."""
from datetime import datetime
from sqlalchemy import JSON, DateTime, String, func
from sqlalchemy.orm import Mapped, mapped_column
from app.db.session import Base


class ToolScenicEvidence(Base):
    __tablename__ = 'tool_scenic_evidence'

    id: Mapped[str] = mapped_column(String(40), primary_key=True)
    city: Mapped[str] = mapped_column(String(100), index=True)
    facts: Mapped[dict] = mapped_column(JSON)
    evidence: Mapped[dict] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
