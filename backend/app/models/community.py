"""Persisted community activity and search observations; no synthetic popularity."""
from datetime import UTC, datetime
from sqlalchemy import DateTime, ForeignKey, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column
from app.db.session import Base
from app.models.base import IdMixin


class DestinationSearch(IdMixin, Base):
    __tablename__ = 'destination_search_events'
    __table_args__ = (UniqueConstraint('city', 'visitor', 'bucket'),)
    city: Mapped[str] = mapped_column(String(100), index=True)
    visitor: Mapped[str] = mapped_column(String(64))
    bucket: Mapped[str] = mapped_column(String(30))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True, default=lambda: datetime.now(UTC))


class GuideProfile(Base):
    __tablename__ = 'guide_community_profiles'
    guide_id: Mapped[int] = mapped_column(ForeignKey('guide_documents.id'), primary_key=True)
    source: Mapped[str] = mapped_column(String(20), default='upload')
    filename: Mapped[str] = mapped_column(String(150), default='')


class GuideView(IdMixin, Base):
    __tablename__ = 'guide_view_events'
    __table_args__ = (UniqueConstraint('guide_id', 'visitor', 'bucket'),)
    guide_id: Mapped[int] = mapped_column(ForeignKey('guide_documents.id'), index=True)
    visitor: Mapped[str] = mapped_column(String(64))
    bucket: Mapped[str] = mapped_column(String(30))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True, default=lambda: datetime.now(UTC))


class GuideLike(Base):
    __tablename__ = 'guide_likes'
    guide_id: Mapped[int] = mapped_column(ForeignKey('guide_documents.id'), primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey('users.id'), primary_key=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(UTC))


class GuideComment(IdMixin, Base):
    __tablename__ = 'guide_comments'
    guide_id: Mapped[int] = mapped_column(ForeignKey('guide_documents.id'), index=True)
    user_id: Mapped[int] = mapped_column(ForeignKey('users.id'), index=True)
    body: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(20), default='visible')
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True, default=lambda: datetime.now(UTC))
