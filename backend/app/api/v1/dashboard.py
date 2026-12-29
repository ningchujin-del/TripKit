from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session
from sqlalchemy import select
from app.models.region import CityRegion
from app.services.regions import get_city, PROVINCES
from app.rbac import permissions, region_for
from app.db.session import get_db
from app.rbac import require
from app.services.dashboard_service import dashboard_stats
from app.services.heatmap_service import cached

router = APIRouter(prefix="/api/dashboard", tags=["dashboard"])
public_router = APIRouter(prefix="/api/public", tags=["public dashboard"])


@public_router.get("/dashboard")
def public_stats(days: int = Query(default=14, ge=7, le=30), timezone: str = Query(default="Asia/Shanghai", max_length=80), db: Session = Depends(get_db)):
    return cached(db, None, {'days': days, 'timezone': timezone}, 'public-dashboard',
                  lambda: public_snapshot(days, timezone, db))


def public_snapshot(days, timezone, db):
    result = stats(days, timezone, None, db)
    result["meta"]["public_view"] = True
    result["meta"]["scope"]["label"] = "公开汇总数据"
    # Public visitors see platform totals, never operational node details or internal role counts.
    result["agents"]["nodes"] = []
    result["users"]["role_distribution"] = []
    return result


@router.get("/stats")
def stats(days: int = Query(default=14, ge=7, le=30, json_schema_extra={"enum": [7, 14, 30]}), timezone: str = Query(default="Asia/Shanghai", max_length=80), user=Depends(require("stats.read")), db: Session = Depends(get_db), province: str = '', city: str = ''):
    if days not in (7, 14, 30):
        raise HTTPException(422, "统计周期仅支持 7、14 或 30 天")
    try:
        ZoneInfo(timezone)
    except (ZoneInfoNotFoundError, ValueError):
        raise HTTPException(422, "无效的统计时区")
    selected = None
    if province or city:
        if province and province not in PROVINCES:
            raise HTTPException(422, '请选择有效的省份')
        if city:
            get_city(db, city, province or None)
            selected = [city]
        else:
            selected = list(db.scalars(select(CityRegion.city).where(CityRegion.province == province)))
        if user and 'scope.all' not in permissions(user):
            if any(value != region_for(db, user) for value in selected):
                raise HTTPException(403, '统计范围超出授权城市')
    return dashboard_stats(db, user, days, timezone, selected_cities=selected, scope_label=' / '.join(v for v in (province, city) if v))
