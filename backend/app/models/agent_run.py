from datetime import datetime

from sqlalchemy import JSON, DateTime, ForeignKey, Index, String, Text, func
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.session import Base
from app.models.base import IdMixin


class AgentRun(IdMixin, Base):
    """一次智能体工作流的完整运行记录。"""

    __tablename__ = "agent_runs"
    __table_args__ = (
        Index('uq_agent_run_request', 'user_id', 'request_key', unique=True),
        Index('ix_agent_runs_user_thread_id', 'user_id', 'thread_id', 'id'),
        Index('ix_agent_runs_user_id_id', 'user_id', 'id'),
        Index('ix_agent_runs_region_started', 'region', 'started_at'),
        Index('ix_agent_runs_guide_id_id', 'guide_document_id', 'id'),
    )

    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    thread_id: Mapped[str | None] = mapped_column(String(64), index=True)  # LangGraph thread
    status: Mapped[str] = mapped_column(
        String(20), default="pending", index=True
    )  # pending / running / succeeded / failed
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    guide_document_id: Mapped[int | None] = mapped_column(ForeignKey('guide_documents.id', ondelete='SET NULL'))
    region: Mapped[str | None] = mapped_column(String(100), index=True)
    requirements: Mapped[dict | None] = mapped_column(JSON)
    request_key: Mapped[str | None] = mapped_column(String(36))
    outcome: Mapped[str | None] = mapped_column(String(30))
    error_message: Mapped[str | None] = mapped_column(Text)
    user_change: Mapped[str | None] = mapped_column(Text)
    monitor_events: Mapped[bool] = mapped_column(default=False, server_default='false')
    user_input: Mapped[str | None] = mapped_column(Text)
    workflow_options: Mapped[dict | None] = mapped_column(JSON)
    pending_input: Mapped[dict | None] = mapped_column(JSON)

    logs: Mapped[list["AgentExecutionLog"]] = relationship(
        back_populates="run", cascade="all, delete-orphan"
    )
    specialist_snapshots: Mapped[list['TravelSpecialistMemory']] = relationship(cascade='all, delete-orphan')


class AgentExecutionLog(IdMixin, Base):
    """智能体工作流中单个节点的执行日志。"""

    __tablename__ = "agent_execution_logs"
    __table_args__ = (Index('ix_agent_logs_run_id_id', 'run_id', 'id'),)

    run_id: Mapped[int] = mapped_column(
        ForeignKey("agent_runs.id", ondelete="CASCADE")
    )
    node_name: Mapped[str] = mapped_column(String(50))
    status: Mapped[str] = mapped_column(String(20))  # succeeded / failed
    input_summary: Mapped[str | None] = mapped_column(Text)
    output_summary: Mapped[str | None] = mapped_column(Text)
    duration_ms: Mapped[int | None] = mapped_column()
    attempts: Mapped[int] = mapped_column(default=1, server_default='1')
    model_calls: Mapped[int] = mapped_column(default=0, server_default='0')
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )

    run: Mapped["AgentRun"] = relationship(back_populates="logs")


class AgentRunEvent(IdMixin, Base):
    """Durable SSE event log. Only the run owner can read full events/results."""
    __tablename__ = 'agent_run_events'
    __table_args__ = (Index('ix_agent_events_run_id_id', 'run_id', 'id'),)
    run_id: Mapped[int] = mapped_column(ForeignKey('agent_runs.id', ondelete='CASCADE'))
    event: Mapped[str] = mapped_column(String(30))
    payload: Mapped[dict] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
