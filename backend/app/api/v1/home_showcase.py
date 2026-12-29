import asyncio
from datetime import UTC
from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool
from app.db.session import get_db
from app.models.agent_run import AgentRun
from app.models.community import DestinationSearch
from app.services.capitals import destination_area
from app.services.city_photos import service_for
from app.services.community_service import catalog, week_bounds

router = APIRouter(prefix='/api/v1/home/showcase', tags=['home'])


class ShowcaseItem(BaseModel):
    region_id: int
    city: str
    area: str
    rank: int
    attraction_name: str = ''
    image_url: str = ''
    image_source: str = ''
    image_kind: str = ''
    hotspot: int


def ranked_cities(db):
    cities = catalog(db)
    start, end = (stamp.astimezone(UTC) for stamp in week_bounds())
    searches = dict(db.execute(select(DestinationSearch.city, func.count()).where(
        DestinationSearch.city.in_(cities), DestinationSearch.created_at >= start,
        DestinationSearch.created_at < end).group_by(DestinationSearch.city)).all())
    plans = dict(db.execute(select(AgentRun.region, func.count()).where(
        AgentRun.region.in_(cities), AgentRun.status == 'succeeded', AgentRun.monitor_events.is_not(True),
        AgentRun.finished_at >= start, AgentRun.finished_at < end).group_by(AgentRun.region)).all())
    ranked = sorted(cities, key=lambda name: (-searches.get(name, 0)-plans.get(name, 0), name))
    return [(city, cities[city], searches.get(city, 0)+plans.get(city, 0)) for city in ranked[:8]]


@router.get('', response_model=list[ShowcaseItem])
async def showcase(request: Request, response: Response, db: Session = Depends(get_db)):
    service = service_for(request)
    rows = await run_in_threadpool(ranked_cities, db)

    async def row(rank, city, destination, hotspot):
        photo = await service.resolve(city, destination.id)
        image_url = photo.image_url if photo.data else ''
        return ShowcaseItem(region_id=destination.id, city=city,
            area=destination_area(city, destination.province), rank=rank,
            attraction_name=photo.attraction_name, image_url=image_url,
            image_source=photo.image_source, image_kind=photo.image_kind, hotspot=hotspot)

    response.headers['Cache-Control'] = 'public, max-age=300, must-revalidate'
    return await asyncio.gather(*(row(rank, city, destination, hotspot)
        for rank, (city, destination, hotspot) in enumerate(rows, 1)))


