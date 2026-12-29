from collections import Counter
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo
from sqlalchemy import select, func
from app.models.destination import Destination
from app.models.attraction import Attraction
from app.models.access import PersonalData
from app.models.community import DestinationSearch, GuideProfile, GuideView, GuideLike, GuideComment
from app.models.agent_run import AgentRun
from app.models.user import User
from app.services.capitals import destination_area
from app.rbac import as_utc
from app.services.destination_catalog import ready_destination_ids


def week_bounds(now=None):
    local = (now or datetime.now(UTC)).astimezone(ZoneInfo('Asia/Shanghai'))
    start = local.replace(hour=0, minute=0, second=0, microsecond=0)-timedelta(days=local.weekday())
    return start, start+timedelta(days=7)


def catalog(db):
    cities = {}
    for d in db.scalars(select(Destination).where(Destination.id.in_(ready_destination_ids(db))).order_by(Destination.id)):
        if d.city and (d.city not in cities or d.name == d.city):
            cities[d.city] = d
    return cities


def matching_cities(db, query):
    term = query.strip().casefold()
    cities = catalog(db)
    found = {d.city for d in db.scalars(select(Destination)) if d.city in cities and any(term in (v or '').casefold() for v in (d.city, d.name, d.province))}
    for name, city in db.execute(select(Attraction.name, Destination.city).join(Destination).where(Destination.id.in_(ready_destination_ids(db)), Attraction.managed_by_id.is_not(None))):
        if term in name.casefold() and city in cities:
            found.add(city)
    return found


def hot_destinations(db, now=None):
    start, end = week_bounds(now)
    cities = catalog(db)
    limit = 8
    searches = dict(db.execute(select(DestinationSearch.city, func.count()).where(
        DestinationSearch.city.in_(cities), DestinationSearch.created_at >= start.astimezone(UTC),
        DestinationSearch.created_at < end.astimezone(UTC)).group_by(DestinationSearch.city)).all())
    plans = dict(db.execute(select(AgentRun.region, func.count(AgentRun.id)).where(
        AgentRun.region.in_(cities), AgentRun.status == 'succeeded', AgentRun.monitor_events.is_not(True),
        AgentRun.finished_at >= start.astimezone(UTC), AgentRun.finished_at < end.astimezone(UTC))
        .group_by(AgentRun.region)).all())
    heat = {city: searches.get(city, 0)+plans.get(city, 0) for city in cities}
    active = {city for city in cities if heat.get(city, 0) > 0}
    if len(active) < min(3, len(cities)):
        active.update(sorted(set(cities)-active)[:min(3, len(cities))-len(active)])
    ranked = sorted(active, key=lambda city: (-heat.get(city, 0), city))[:limit]
    items = [dict(id=cities[city].id, name=cities[city].name, city=city, province=cities[city].province,
                  description=cities[city].description, area=destination_area(city, cities[city].province),
                  heat=heat.get(city, 0), weekly_searches=searches.get(city, 0),
                  weekly_ai_plans=plans.get(city, 0), rank=i+1) for i, city in enumerate(ranked)]
    return dict(items=items, meta=dict(from_date=start.date().isoformat(), to_date=(end-timedelta(days=1)).date().isoformat(), timezone='Asia/Shanghai', eligible_cities=len(cities), top_limit=limit, searched_cities=sum(searches.get(c,0)>0 for c in cities)))


def guide_summaries(db, docs):
    from app.services.guide_covers import guide_cover
    ids = [d.id for d in docs]
    if not ids:
        return []
    def counts(model, condition=None):
        q = select(model.guide_id, func.count()).where(model.guide_id.in_(ids))
        if condition is not None:
            q = q.where(condition)
        return dict(db.execute(q.group_by(model.guide_id)).all())
    views, likes, comments = counts(GuideView), counts(GuideLike), counts(GuideComment, GuideComment.status=='visible')
    favorites = Counter()
    for row in db.scalars(select(PersonalData)):
        favorites.update(set(row.favorites or []))
    profiles = {p.guide_id:p for p in db.scalars(select(GuideProfile).where(GuideProfile.guide_id.in_(ids)))}
    verified = set(db.scalars(select(AgentRun.guide_document_id).where(AgentRun.guide_document_id.in_(ids))))
    authors = {u.id:u.username for u in db.scalars(select(User).where(User.id.in_({d.owner_id for d in docs})))}
    result=[]
    for d in docs:
        payload = d.payload if isinstance(d.payload,dict) else {}
        source = 'agent' if d.id in verified else 'upload' if d.id in profiles else 'manual'
        metrics = dict(views=views.get(d.id,0),likes=likes.get(d.id,0),comments=comments.get(d.id,0),favorites=favorites.get('guide:'+str(d.id),0))
        score=metrics['views']+metrics['likes']*3+metrics['comments']*2+metrics['favorites']*4
        result.append(dict(id=d.id,title=d.title,city=d.region,region=d.region,status=d.status,author=authors.get(d.owner_id,'旅行者'),source=source,filename=profiles[d.id].filename if d.id in profiles else '',
                           excerpt=str(payload.get('article') or ' · '.join(str(day.get('title','')) for day in payload.get('days',[]) if isinstance(day,dict)))[:180],
                           days=0 if payload.get('format')=='article' else len(payload.get('days',[])),created_at=as_utc(d.created_at).isoformat() if d.created_at else None,updated_at=as_utc(d.updated_at).isoformat(),metrics=metrics,hot_score=score,cover=guide_cover(db,d)))
    return result
