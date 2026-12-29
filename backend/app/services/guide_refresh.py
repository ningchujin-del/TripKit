from copy import deepcopy
from types import SimpleNamespace

from sqlalchemy import select

from app.models.attraction import Attraction
from app.models.destination import Destination
from app.services.destination_catalog import guide_available, ready_cities


def refresh_stops(db, payload):
    result = deepcopy(payload if isinstance(payload, dict) else {})
    destination = (result.get('requirements') or {}).get('destination')
    days = result.get('days')
    if not isinstance(days, list):
        return result
    ids = {stop.get('attractionId', stop.get('attraction_id'))
           for day in days if isinstance(day, dict)
           for stop in day.get('stops', []) if isinstance(stop, dict)}
    ids = {ident for ident in ids if type(ident) is int}
    current = {}
    if ids:
        current = {row.id:row for row in db.scalars(select(Attraction).join(Destination).where(
            Attraction.id.in_(ids), Destination.city == destination,
            Attraction.managed_by_id.is_not(None)))}
    for day in days:
        if not isinstance(day, dict) or not isinstance(day.get('stops'), list):
            continue
        for stop in day['stops']:
            if not isinstance(stop, dict):
                continue
            ident = stop.get('attractionId', stop.get('attraction_id'))
            if type(ident) is not int:
                continue
            attraction = current.get(ident)
            if attraction is None:
                stop['stale'] = True
                continue
            stop.pop('stale', None)
            stop['name'] = attraction.name
            stop['address'] = attraction.address or ''
            cover = attraction.cover_image or ''
            stop['cover_image'] = cover
            stop['image'] = cover
            if cover:
                stop['imageKind'] = 'source_photo'
            else:
                stop.pop('imageKind', None)
            stop['ticket_price'] = float(attraction.ticket_price) if attraction.ticket_price is not None else None
            stop['ticket_price_known'] = attraction.ticket_price is not None
            stop['cost'] = stop['ticket_price']
            stop['costKnown'] = stop['ticket_price_known']
    return result


def guide_available_after_refresh(db, document, payload):
    refreshed = refresh_stops(db, payload)
    if guide_available(db, SimpleNamespace(payload=refreshed)):
        return True, refreshed
    stale_ids = set()
    has_other_reference = False
    for day in refreshed.get('days', []) if isinstance(refreshed.get('days'), list) else []:
        if not isinstance(day, dict):
            continue
        for stop in day.get('stops', []) if isinstance(day.get('stops'), list) else []:
            if not isinstance(stop, dict):
                continue
            ident = stop.get('attractionId', stop.get('attraction_id'))
            if stop.get('stale') and type(ident) is int:
                stale_ids.add(ident)
            elif ident is not None:
                has_other_reference = True
    if not stale_ids:
        return False, refreshed
    sanitized = deepcopy(refreshed)
    for day in sanitized.get('days', []) if isinstance(sanitized.get('days'), list) else []:
        if isinstance(day, dict) and isinstance(day.get('stops'), list):
            day['stops'] = [stop for stop in day['stops'] if not (isinstance(stop, dict) and stop.get('stale'))]
    live_ids = set(db.scalars(select(Attraction.id).join(Destination).where(
        Destination.city == (sanitized.get('requirements') or {}).get('destination'),
        Attraction.managed_by_id.is_not(None))))
    sanitized['attraction_ids'] = [ident for ident in sanitized.get('attraction_ids', [])
                                   if type(ident) is int and ident in live_ids]
    sanitized_document = SimpleNamespace(payload=sanitized)
    if guide_available(db, sanitized_document):
        return True, refreshed
    city = (sanitized.get('requirements') or {}).get('destination')
    if not has_other_reference and city in ready_cities(db):
        return True, refreshed
    return False, refreshed
