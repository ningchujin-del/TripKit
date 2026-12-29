"""RBAC scopes, canonical guides and account-owned personal data."""
from datetime import UTC, datetime
from sqlalchemy import JSON, DateTime, ForeignKey, Index, String, Text
from sqlalchemy.orm import Mapped, mapped_column
from app.db.session import Base
from app.models.base import IdMixin


class UserScope(Base):
    __tablename__ = "user_scopes"
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), primary_key=True)
    region: Mapped[str] = mapped_column(String(100))


class GuideDocument(IdMixin, Base):
    __tablename__ = "guide_documents"
    __table_args__ = (
        Index('ix_guides_owner_updated', 'owner_id', 'updated_at'),
        Index('ix_guides_status_region_id', 'status', 'region', 'id'),
    )
    owner_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    title: Mapped[str] = mapped_column(String(150))
    region: Mapped[str] = mapped_column(String(100), index=True)
    status: Mapped[str] = mapped_column(String(20), default="draft")
    payload: Mapped[dict] = mapped_column(JSON)
    review_note: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(UTC))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(UTC))


class SystemSetting(Base):
    __tablename__ = "system_settings"
    key: Mapped[str] = mapped_column(String(100), primary_key=True)
    value: Mapped[dict] = mapped_column(JSON)


class PersonalData(Base):
    __tablename__ = "personal_data"
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), primary_key=True)
    favorites: Mapped[list] = mapped_column(JSON, default=list)
    recent: Mapped[list] = mapped_column(JSON, default=list)
    # Editable account preferences belong with favorites/recent, not an append-only history.
    preferences: Mapped[dict] = mapped_column(JSON, default=dict, server_default='{}')


class LocalContent(IdMixin, Base):
    __tablename__ = "local_contents"
    region: Mapped[str] = mapped_column(String(100), index=True)
    kind: Mapped[str] = mapped_column(String(20))
    title: Mapped[str] = mapped_column(String(150))
    body: Mapped[str] = mapped_column(Text)
    published: Mapped[bool] = mapped_column(default=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(UTC))
