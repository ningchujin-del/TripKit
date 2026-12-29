"""Shared attraction identity for manual entry and collection."""
import hashlib
import json
import unicodedata

from sqlalchemy import or_, select
from sqlalchemy.exc import IntegrityError

IDENTITY_INDEXES = {'uq_attractions_identity', 'uq_attractions_poi_identity'}


def normalize(value):
    text = unicodedata.normalize('NFKC', value or '').casefold()
    return ''.join(c for c in text if not c.isspace() and unicodedata.category(c)[0] not in {'P', 'Z', 'C'})


def name_identity(city, name):
    city, name = normalize(city).removesuffix('市'), normalize(name)
    # A city prefix is a presentation difference, not a second attraction.
    for prefix in (city + '市', city):
        if city and name.startswith(prefix) and len(name) - len(prefix) >= 2:
            name = name[len(prefix):]
            break
    if not city or not name:
        raise ValueError('景点所属城市和名称不能为空')
    return city, name


def identity_keys(city, name, poi_id=None):
    city, name = name_identity(city, name)
    def digest(value):
        return hashlib.sha256(json.dumps([city, value], ensure_ascii=False).encode()).hexdigest()
    return digest(name), digest('amap:' + str(poi_id).strip()) if poi_id and str(poi_id).strip() else None


def find_existing(db, city, name, poi_id=None, *, excluding=None):
    from app.models.attraction import Attraction
    name_key, poi_key = identity_keys(city, name, poi_id)
    filters = [Attraction.identity_key == name_key]
    if poi_key:
        filters.append(Attraction.poi_identity_key == poi_key)
    query = select(Attraction).where(or_(*filters))
    if excluding is not None:
        query = query.where(Attraction.id != excluding)
    return db.scalar(query.order_by(Attraction.id).limit(1))


def duplicate_message(row):
    return f'本市景点「{row.name}」（ID：{row.id}）已存在，请修改已有景点，不能重复新增'


def is_identity_conflict(error):
    constraint = getattr(getattr(error.orig, 'diag', None), 'constraint_name', None)
    return constraint in IDENTITY_INDEXES or any(
        value in str(error.orig) for value in ('attractions.identity_key', 'attractions.poi_identity_key'))


def add_attraction(db, destination, user_id, values):
    """Return (new row, existing row); never overwrite an existing attraction.

    The savepoint keeps earlier batch items intact if a concurrent writer wins
    the unique index race after our initial lookup.
    """
    from app.models.attraction import Attraction
    existing = find_existing(db, destination.city, values['name'], values.get('poi_id'))
    if existing:
        return None, existing
    try:
        with db.begin_nested():
            row = Attraction(**{**values, 'destination_id': destination.id, 'managed_by_id': user_id})
            db.add(row)
            db.flush()
        return row, None
    except IntegrityError as error:
        if not is_identity_conflict(error):
            raise
        existing = find_existing(db, destination.city, values['name'], values.get('poi_id'))
        if existing is None:
            raise
        return None, existing
