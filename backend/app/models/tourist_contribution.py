"""User-authored supplements remain separate from administrator scenic facts."""
from datetime import UTC, datetime, date
from sqlalchemy import Date, DateTime, ForeignKey, Integer, JSON, LargeBinary, String, Text
from sqlalchemy.orm import Mapped, mapped_column
from app.db.session import Base
from app.models.base import IdMixin


class TouristContribution(IdMixin, Base):
    __tablename__ = 'tourist_contributions'
    kind: Mapped[str] = mapped_column(String(12), index=True)
    user_id: Mapped[int] = mapped_column(ForeignKey('users.id'), index=True)
    guide_id: Mapped[int | None] = mapped_column(ForeignKey('guide_documents.id', ondelete='CASCADE'), index=True)
    attraction_id: Mapped[int | None] = mapped_column(ForeignKey('attractions.id', ondelete='CASCADE'), index=True)
    replaces_id: Mapped[int | None] = mapped_column(ForeignKey('tourist_contributions.id', ondelete='SET NULL'))
    city: Mapped[str] = mapped_column(String(100), index=True)
    title: Mapped[str] = mapped_column(String(150))
    content: Mapped[dict] = mapped_column(JSON, default=dict)
    taken_on: Mapped[date | None] = mapped_column(Date, nullable=True)
    image_data: Mapped[bytes | None] = mapped_column(LargeBinary, deferred=True, nullable=True)
    mime: Mapped[str] = mapped_column(String(30), default='')
    digest: Mapped[str] = mapped_column(String(64), default='')
    width: Mapped[int] = mapped_column(Integer, default=0)
    height: Mapped[int] = mapped_column(Integer, default=0)
    revision: Mapped[int] = mapped_column(Integer, default=1)
    knowledge_source_id: Mapped[int | None] = mapped_column(ForeignKey('knowledge_sources.id', ondelete='SET NULL'), index=True)
    status: Mapped[str] = mapped_column(String(20), default='pending', index=True)
    review_note: Mapped[str] = mapped_column(Text, default='')
    reviewer_id: Mapped[int | None] = mapped_column(ForeignKey('users.id'))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(UTC))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(UTC))

