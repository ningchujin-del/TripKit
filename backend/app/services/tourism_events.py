"""Record observations in the business transaction; retries cannot inflate heat."""
import hashlib
from datetime import UTC, datetime
from sqlalchemy import select
from app.models.attraction import Attraction
from app.models.destination import Destination
from app.models.tourism_behavior import TourismBehavior

WEIGHTS = {'view': 1, 'favorite': 3, 'generate': 5, 'navigate': 8}


def record_behavior(db, spot_id, action, visitor, *, user=None, identity=None, stamp=None):
    stamp = stamp or datetime.now(UTC)
    # Views/navigation: at most once per visitor/spot/30min. Favorites: once per
    # account/spot lifetime, so repeated toggles do not manufacture popularity.
    period = identity or ('once' if action == 'favorite' else str(int(stamp.timestamp()) // 1800))
    key = hashlib.sha256(f'{visitor}:{spot_id}:{action}:{period}'.encode()).hexdigest()
    values = dict(spot_id=spot_id, action_type=action, visitor=visitor, event_key=key,
                  user_id=user.id if user else None, origin_province=user.home_province if user else None,
                  created_at=stamp, source_id=identity if action == 'generate' else None)
    # ON CONFLICT protects simultaneous requests as well as sequential retries.
    dialect = db.get_bind().dialect.name
    if dialect in ('postgresql', 'sqlite'):
        if dialect == 'postgresql':
            from sqlalchemy.dialects.postgresql import insert
        else:
            from sqlalchemy.dialects.sqlite import insert
        db.execute(insert(TourismBehavior).values(**values).on_conflict_do_nothing(index_elements=['event_key']))
    elif not db.scalar(select(TourismBehavior.id).where(TourismBehavior.event_key == key)):
        db.add(TourismBehavior(**values))


def record_generated(db, user, document, identity):
    # Only authoritative catalog IDs; never assign every stop to the first city point.
    ids = {x for x in document.payload.get('attraction_ids', []) if isinstance(x, int) and not isinstance(x, bool)}
    valid = db.scalars(select(Attraction.id).join(Destination).where(
        Attraction.id.in_(ids), Destination.city == document.region))
    visitor = hashlib.sha256(f'user:{user.id}'.encode()).hexdigest()
    for spot_id in valid:
        record_behavior(db, spot_id, 'generate', visitor, user=user, identity=identity)


def personal_behavior(db, user, key, action):
    kind, _, raw = key.partition(':')
    if kind == 'attraction' and raw.isdecimal() and action in ('view', 'favorite'):
        visitor = hashlib.sha256(f'user:{user.id}'.encode()).hexdigest()
        record_behavior(db, int(raw), action, visitor, user=user)
