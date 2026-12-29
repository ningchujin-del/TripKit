from sqlalchemy import ForeignKey, String
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.session import Base
from app.models.base import IdMixin


class Destination(IdMixin, Base):
    __tablename__ = "destinations"

    name: Mapped[str] = mapped_column(String(100), index=True)
    country: Mapped[str] = mapped_column(String(50), default="中国")
    province: Mapped[str | None] = mapped_column(String(50))
    city: Mapped[str | None] = mapped_column(String(50))
    description: Mapped[str | None] = mapped_column(String)
    created_by_id: Mapped[int | None] = mapped_column(ForeignKey('users.id'), index=True)

    attractions: Mapped[list["Attraction"]] = relationship(back_populates="destination")
