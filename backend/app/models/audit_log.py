from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, String, func
from sqlalchemy.orm import Mapped, mapped_column

from app.db.session import Base
from app.models.base import IdMixin


class AuditLog(IdMixin, Base):
    """操作审计日志：记录谁在什么时间做了什么操作。"""

    __tablename__ = "audit_logs"

    operator_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), index=True
    )
    action: Mapped[str] = mapped_column(String(50))  # login / create_plan / delete_user ...
    resource: Mapped[str | None] = mapped_column(String(100))  # 操作对象描述
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), index=True
    )
