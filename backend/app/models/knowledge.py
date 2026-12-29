"""Versioned tourism evidence. SQLite JSON vectors are only for isolated tests."""
from datetime import UTC, datetime
from sqlalchemy import Boolean, DateTime, ForeignKey, Index, Integer, JSON, LargeBinary, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column
from pgvector.sqlalchemy import Vector
from app.db.session import Base
from app.models.base import IdMixin


class KnowledgeSource(IdMixin, Base):
    __tablename__ = 'knowledge_sources'
    __table_args__ = (
        Index('ix_knowledge_sources_region_status_profile', 'region', 'status', 'embedding_profile'),
        Index('ix_knowledge_sources_status_id', 'status', 'id'),
    )
    source_key: Mapped[str] = mapped_column(String(100), unique=True)
    region: Mapped[str] = mapped_column(String(100), index=True)
    title: Mapped[str] = mapped_column(String(200))
    kind: Mapped[str] = mapped_column(String(20))
    filename: Mapped[str] = mapped_column(String(255), default='')
    attraction_id: Mapped[int | None] = mapped_column(ForeignKey('attractions.id', ondelete='CASCADE'), unique=True)
    created_by_id: Mapped[int | None] = mapped_column(ForeignKey('users.id', ondelete='SET NULL'))
    content: Mapped[str] = mapped_column(Text)
    content_hash: Mapped[str] = mapped_column(String(64))
    facts: Mapped[dict] = mapped_column(JSON, default=dict)
    provenance: Mapped[dict] = mapped_column(JSON, default=dict)
    revision: Mapped[int] = mapped_column(Integer, default=1)
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    status: Mapped[str] = mapped_column(String(20), default='pending')
    error: Mapped[str] = mapped_column(String(300), default='')
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    embedding_profile: Mapped[str] = mapped_column(String(64), default='')
    chunk_count: Mapped[int] = mapped_column(Integer, default=0)
    import_attractions: Mapped[bool] = mapped_column(Boolean, default=False)
    import_status: Mapped[str] = mapped_column(String(20), default='skipped')
    import_report: Mapped[dict] = mapped_column(JSON, default=dict)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(UTC))


class KnowledgeChunk(IdMixin, Base):
    __tablename__ = 'knowledge_chunks'
    __table_args__ = (UniqueConstraint('source_id', 'ordinal'),)
    source_id: Mapped[int] = mapped_column(ForeignKey('knowledge_sources.id', ondelete='CASCADE'))
    ordinal: Mapped[int] = mapped_column(Integer)
    revision: Mapped[int] = mapped_column(Integer)
    content: Mapped[str] = mapped_column(Text)
    facts: Mapped[dict] = mapped_column(JSON, default=dict)
    embedding_profile: Mapped[str] = mapped_column(String(64), index=True)
    embedding: Mapped[list] = mapped_column(JSON().with_variant(Vector(), 'postgresql'))


class KnowledgeImage(IdMixin, Base):
    """Private source images and their independent VL embedding space."""
    __tablename__ = 'knowledge_images'
    __table_args__ = (
        UniqueConstraint('source_id', 'ordinal'),
        Index('ix_knowledge_images_status_id', 'status', 'id'),
    )
    source_id: Mapped[int] = mapped_column(ForeignKey('knowledge_sources.id', ondelete='CASCADE'))
    ordinal: Mapped[int] = mapped_column(Integer)
    page: Mapped[int | None] = mapped_column(Integer)
    context: Mapped[str] = mapped_column(Text, default='')
    data: Mapped[bytes] = mapped_column(LargeBinary, deferred=True)
    mime: Mapped[str] = mapped_column(String(50), default='image/jpeg')
    digest: Mapped[str] = mapped_column(String(64))
    width: Mapped[int] = mapped_column(Integer)
    height: Mapped[int] = mapped_column(Integer)
    revision: Mapped[int] = mapped_column(Integer, default=1)
    status: Mapped[str] = mapped_column(String(20), default='pending')
    error: Mapped[str] = mapped_column(String(300), default='')
    embedding_profile: Mapped[str] = mapped_column(String(64), default='', index=True)
    embedding: Mapped[list | None] = mapped_column(JSON().with_variant(Vector(), 'postgresql'), nullable=True, deferred=True)
