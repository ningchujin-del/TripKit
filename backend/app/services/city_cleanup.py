"""Explicit maintenance cleanup; never run automatically on startup."""
from datetime import UTC, datetime
from fastapi import HTTPException
from sqlalchemy import select, update
from app.models.region import CityRegion
from app.models.destination import Destination
from app.models.attraction import Attraction
from app.models.access import SystemSetting
from app.models.agent_run import AgentRun
from app.models.deletion import DeletionRequest
from app.models.audit_log import AuditLog
from app.services.destination_catalog import regional_operators
from app.services.deletion_service import execute_delete
from app.services.regions import excluded_catalog_cities


def unmanaged_cities(db):
    catalog = set(db.scalars(select(CityRegion.city)))
    catalog.update(city for city in db.scalars(select(Destination.city)) if city)
    return catalog - regional_operators(db)


def cleanup_unmanaged_cities(db):
    """Caller must back up data first and commit this operation atomically."""
    cities = unmanaged_cities(db)
    if db.scalar(select(AgentRun.id).where(AgentRun.region.in_(cities), AgentRun.status.in_(['pending', 'running']))):
        raise HTTPException(409, '待清理城市仍有任务运行，请等待任务结束')
    destinations = list(db.scalars(select(Destination).where(Destination.city.in_(cities))))
    ids = [d.id for d in destinations]
    attractions = list(db.scalars(select(Attraction).where(Attraction.destination_id.in_(ids))))
    now = datetime.now(UTC)
    for kind, rows in [('attractions', attractions), ('destinations', destinations)]:
        for row in rows:
            db.execute(update(DeletionRequest).where(DeletionRequest.pending_key == f'{kind}:{row.id}').values(
                status='invalidated', pending_key=None, reviewed_at=now, review_note='无地区管理员城市清理，原资源已备份后删除'))
            execute_delete(db, kind, row)
    # Canonical guides keep their region and evidence; no old itinerary FK remains.
    for row in db.scalars(select(CityRegion).where(CityRegion.city.in_(cities))):
        db.delete(row)
    excluded = sorted(excluded_catalog_cities(db) | cities)
    setting = db.get(SystemSetting, 'city_catalog_exclusions')
    if setting:
        setting.value = {'cities': excluded}
    else:
        db.add(SystemSetting(key='city_catalog_exclusions', value={'cities': excluded}))
    for city in sorted(cities):
        db.add(AuditLog(action='unmanaged_city_cleanup', resource=f'city:{city}'))
    db.flush()
    return dict(cities=sorted(cities), destinations=len(destinations), attractions=len(attractions))
