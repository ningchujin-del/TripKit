from decimal import Decimal

from sqlalchemy import Float, ForeignKey, Index, Numeric, String, Text, event, select
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.session import Base
from app.models.base import IdMixin


class Attraction(IdMixin, Base):
    __tablename__ = "attractions"
    __table_args__ = (
        Index('uq_attractions_identity', 'identity_key', unique=True),
        Index('uq_attractions_poi_identity', 'poi_identity_key', unique=True),
    )

    destination_id: Mapped[int] = mapped_column(
        ForeignKey("destinations.id", ondelete="CASCADE"), index=True
    )
    name: Mapped[str] = mapped_column(String(100), index=True)
    identity_key: Mapped[str] = mapped_column(String(64))
    poi_id: Mapped[str | None] = mapped_column(String(100))
    poi_identity_key: Mapped[str | None] = mapped_column(String(64))
    address: Mapped[str | None] = mapped_column(String(255))
    latitude: Mapped[float | None] = mapped_column(Float)
    longitude: Mapped[float | None] = mapped_column(Float)
    ticket_price: Mapped[Decimal | None] = mapped_column(Numeric(10, 2))
    managed_by_id: Mapped[int | None] = mapped_column(ForeignKey('users.id'), index=True)
    description: Mapped[str | None] = mapped_column(Text)
    opening_hours: Mapped[str | None] = mapped_column(String(300))
    contact_phone: Mapped[str | None] = mapped_column(String(50))
    cover_image: Mapped[str | None] = mapped_column(Text)
    category: Mapped[str] = mapped_column(String(50), default='其他', server_default='其他')
    level: Mapped[str] = mapped_column(String(10), default='', server_default='')
    coordinate_system: Mapped[str] = mapped_column(String(12), default='GCJ02', server_default='GCJ02')

    destination: Mapped["Destination"] = relationship(back_populates="attractions")


@event.listens_for(Attraction, 'before_insert')
@event.listens_for(Attraction, 'before_update')
def set_identity(mapper, connection, row):
    # Every ORM writer gets the same identity, including future ingestion paths.
    from app.models.destination import Destination
    from app.services.attraction_identity import identity_keys
    city = connection.scalar(select(Destination.city).where(Destination.id == row.destination_id))
    row.poi_id = (row.poi_id or '').strip() or None
    row.identity_key, row.poi_identity_key = identity_keys(city, row.name, row.poi_id)
