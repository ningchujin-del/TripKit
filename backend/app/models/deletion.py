"""Durable deletion approvals; history survives removal of the target resource."""
from datetime import UTC, datetime
from sqlalchemy import JSON, DateTime, ForeignKey, String, Text
from sqlalchemy.orm import Mapped, mapped_column
from app.db.session import Base
from app.models.base import IdMixin


class DeletionRequest(IdMixin, Base):
    __tablename__ = 'deletion_requests'
    resource_type: Mapped[str] = mapped_column(String(40))
    resource_id: Mapped[int] = mapped_column()
    title: Mapped[str] = mapped_column(String(200))
    region: Mapped[str] = mapped_column(String(100), default='')
    requester_id: Mapped[int] = mapped_column(ForeignKey('users.id'), index=True)
    reviewer_id: Mapped[int | None] = mapped_column(ForeignKey('users.id'))
    reason: Mapped[str] = mapped_column(Text)
    review_note: Mapped[str] = mapped_column(Text, default='')
    status: Mapped[str] = mapped_column(String(20), default='pending', index=True)
    # A nullable unique key prevents duplicate pending requests across processes.
    pending_key: Mapped[str | None] = mapped_column(String(100), unique=True)
    snapshot: Mapped[dict] = mapped_column(JSON)
    fingerprint: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(UTC))
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
