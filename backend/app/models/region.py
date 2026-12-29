from sqlalchemy import String
from sqlalchemy.orm import Mapped, mapped_column
from app.db.session import Base
from app.models.base import IdMixin


class CityRegion(IdMixin, Base):
    __tablename__ = 'city_regions'
    province: Mapped[str] = mapped_column(String(50), index=True)
    city: Mapped[str] = mapped_column(String(50), unique=True, index=True)
    plate_prefix: Mapped[str | None] = mapped_column(String(10))
