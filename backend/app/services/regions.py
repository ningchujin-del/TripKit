"""One persisted province/city catalog for identity, content and authorization UI."""
import secrets
from fastapi import HTTPException
from sqlalchemy import select
from app.models.region import CityRegion
from app.models.destination import Destination
from app.models.user import User
from app.models.access import UserScope, SystemSetting
from app.services.capitals import CAPITALS

CAPITAL_PLATES = ['京A','津A','冀A','晋A','蒙A','辽A','吉A','黑A','沪A','苏A','浙A','皖A','闽A','赣A','鲁A','豫A','鄂A','湘A','粤A','桂A','琼A','渝A','川A','贵A','云A','藏A','陕A','甘A','青A','宁A','新A','台北','香港','澳门']
PROVINCES = list(dict.fromkeys(r[1] for r in CAPITALS))
# Additional commonly used cities. Other cities are added explicitly with their prefix.
EXTRA_CITIES = [('广东省','深圳','粤B'),('广东省','珠海','粤C'),('广东省','汕头','粤D'),
    ('广东省','佛山','粤E'),('广东省','东莞','粤S'),('广东省','中山','粤T'),
    ('江苏省','苏州','苏E'),('江苏省','无锡','苏B'),('浙江省','宁波','浙B'),
    ('福建省','厦门','闽D'),('山东省','青岛','鲁B'),('辽宁省','大连','辽B'),
    ('湖南省','张家界','湘G'),('广西壮族自治区','桂林','桂C'),('海南省','三亚','琼B'),
    ('云南省','丽江','云P'),('云南省','大理','云L')]


def normalize_province(value):
    value = (value or '').strip()
    return next((p for p in PROVINCES if value and value in province_aliases(p)), value)


def province_aliases(value):
    names = [value]
    for suffix in ('壮族自治区','回族自治区','维吾尔自治区','特别行政区','自治区','省','市'):
        if value.endswith(suffix):
            names.append(value.removesuffix(suffix))
            break
    return names


def excluded_catalog_cities(db):
    row = db.get(SystemSetting, 'city_catalog_exclusions')
    return set(row.value.get('cities', [])) if row else set()


def seed_catalog(db):
    excluded = excluded_catalog_cities(db)
    existing = {r.city: r for r in db.scalars(select(CityRegion))}
    references = [(r[1], r[0], prefix) for r, prefix in zip(CAPITALS, CAPITAL_PLATES)] + EXTRA_CITIES
    for province, city, prefix in references:
        if city not in existing and city not in excluded:
            row = CityRegion(province=province, city=city, plate_prefix=prefix)
            db.add(row)
            existing[city] = row
    for destination in db.scalars(select(Destination)):
        city = destination.city
        if city and city not in existing and city not in excluded:
            province = normalize_province(destination.province)
            if province in PROVINCES:
                row = CityRegion(province=province, city=city, plate_prefix=None)
                db.add(row)
                existing[city] = row
    db.flush()


def get_city(db, city, province=None, require_plate=False):
    row = db.scalar(select(CityRegion).where(CityRegion.city == city))
    if not row or (province is not None and normalize_province(province) != row.province):
        raise HTTPException(422, '请选择有效的省份和城市，城市必须属于所选省份')
    if require_plate and not row.plate_prefix:
        raise HTTPException(422, '该城市尚未配置城市编号，请联系系统管理员完善城市资料')
    return row


def generate_public_id(db, city):
    row = get_city(db, city, require_plate=True)
    for _ in range(30):
        value = f'{row.city}-{row.plate_prefix}{secrets.randbelow(100_000_000):08d}'
        if not db.scalar(select(User.id).where(User.public_id == value)):
            return value
    raise HTTPException(503, '账号编号生成繁忙，请重试')


def initialize_identities(db):
    """Backfill only known account locations; never invent a resident city."""
    for user in db.scalars(select(User).where(User.public_id.is_(None), User.status != 'deleted')):
        scope = db.get(UserScope, user.id)
        city = user.home_city or (scope.region if scope else '')
        region = db.scalar(select(CityRegion).where(CityRegion.city == city)) if city else None
        if region and region.plate_prefix:
            user.home_city, user.home_province = region.city, region.province
            user.public_id = generate_public_id(db, region.city)
    db.flush()


def city_json(row):
    return dict(id=row.id, province=row.province, city=row.city, plate_prefix=row.plate_prefix or '',
                identity_ready=bool(row.plate_prefix))


def region_tree(db, allowed_city=None):
    query = select(CityRegion).order_by(CityRegion.province, CityRegion.city)
    if allowed_city is not None:
        query = query.where(CityRegion.city == allowed_city)
    result = []
    rows = list(db.scalars(query))
    for province in PROVINCES:
        cities = [city_json(r) for r in rows if r.province == province]
        if cities or allowed_city is None:
            result.append(dict(province=province, cities=cities))
    return result
