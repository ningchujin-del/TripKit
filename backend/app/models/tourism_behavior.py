"""Append-only, server-attributed attraction observations (never seeded in production)."""
from datetime import UTC, datetime
from sqlalchemy import DateTime, ForeignKey, Index, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column
from app.db.session import Base
from app.models.base import IdMixin


class TourismBehavior(IdMixin, Base):
    __tablename__ = 'tourism_behaviors'
    __table_args__ = (
        UniqueConstraint('event_key', name='uq_tourism_event_key'),
        Index('ix_tourism_spot_time_action', 'spot_id', 'created_at', 'action_type'),
        Index('ix_tourism_time_spot', 'created_at', 'spot_id'),
    )
    spot_id: Mapped[int | None] = mapped_column(ForeignKey('attractions.id', ondelete='SET NULL'))
    user_id: Mapped[int | None] = mapped_column(ForeignKey('users.id', ondelete='SET NULL'))
    visitor: Mapped[str] = mapped_column(String(64))
    action_type: Mapped[str] = mapped_column(String(16))
    event_key: Mapped[str] = mapped_column(String(64))
    source_id: Mapped[str | None] = mapped_column(String(100))
    origin_province: Mapped[str | None] = mapped_column(String(50))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(UTC))
