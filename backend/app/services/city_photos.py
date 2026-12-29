import asyncio
import base64
from dataclasses import dataclass
from hashlib import sha256
import ipaddress
from time import monotonic
from urllib.parse import quote, urlsplit, urlunsplit

import httpx
from sqlalchemy import select
from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.responses import RedirectResponse
from starlette.concurrency import run_in_threadpool

from app.agents.tools.public_web import PublicWebReader
from app.agents.tools.video_metadata import public_url
from app.db.session import SessionLocal
from app.models.access import PersonalData
from app.models.attraction import Attraction
from app.models.destination import Destination
from app.models.knowledge import KnowledgeImage, KnowledgeSource
from app.models.tourist_contribution import TouristContribution
from app.models.user import User
from app.services.destination_catalog import ready_destination_ids
from app.services.knowledge_media import normalized_image
from app.rbac import as_utc

TTL_SECONDS = 1800
SOURCE_TIMEOUT = 8
router = APIRouter(prefix='/api/v1/city-photos', tags=['city photos'])


@dataclass
class CityPhoto:
    city: str
    attraction_name: str = ''
    image_url: str = ''
    image_kind: str = ''
    image_source: str = ''
    data: bytes | None = None
    region_id: int | None = None
    revision: str = ''


def candidate_attractions(db, city):
    destination_ids = ready_destination_ids(db)
    return list(db.execute(select(Attraction, Destination).where(
        Attraction.destination_id.in_(destination_ids), Attraction.destination_id == Destination.id,
        Destination.city == city, Attraction.managed_by_id.is_not(None)).order_by(Attraction.id.desc())))


def city_cover_candidates(db, city):
    rows = [(attraction, destination) for attraction, destination in candidate_attractions(db, city)
            if attraction.cover_image]
    if not rows:
        return []
    ids = {attraction.id for attraction, _ in rows}
    updates = dict(db.execute(select(KnowledgeSource.attraction_id, KnowledgeSource.updated_at).where(
        KnowledgeSource.attraction_id.in_(ids), KnowledgeSource.kind == 'attraction')).all())
    popularity = {ident:0 for ident in ids}
    for favorites, recent in db.execute(select(PersonalData.favorites, PersonalData.recent)):
        referenced = set(favorites or ()) | set(recent or ())
        for ident in ids:
            if f'attraction:{ident}' in referenced:
                popularity[ident] += 1
    rows.sort(key=lambda pair:(as_utc(updates[pair[0].id]).timestamp() if updates.get(pair[0].id) else 0,
                               popularity[pair[0].id], pair[0].id), reverse=True)
    return [(attraction.name, attraction.cover_image, updates.get(attraction.id))
            for attraction, _ in rows]


def city_snapshot(city, factory):
    with factory() as db:
        covers = city_cover_candidates(db, city)
        photos = [(name, cover, cover if isinstance(cover, str) and cover.startswith(('http://','https://'))
                   else 'regional_database', 'admin_cover') for name, cover, _ in covers]
        rows = candidate_attractions(db, city)
        names = {attraction.id:attraction.name for attraction, _ in rows}
        if names:
            contributions = db.scalars(select(TouristContribution).join(
                User, User.id == TouristContribution.user_id).where(
                TouristContribution.city == city, TouristContribution.attraction_id.in_(names),
                TouristContribution.kind == 'photo', TouristContribution.status == 'approved',
                User.status == 'active', TouristContribution.image_data.is_not(None)
            ).order_by(TouristContribution.id.desc()).limit(2))
            photos.extend((names[row.attraction_id], row.image_data,
                f'/api/community/contributions/{row.id}/image', 'tourist_photo') for row in contributions)
            images = db.execute(select(KnowledgeImage, KnowledgeSource).join(KnowledgeSource).where(
                KnowledgeSource.attraction_id.in_(names), KnowledgeSource.region == city,
                KnowledgeSource.active.is_(True), KnowledgeSource.kind != 'tourist_photo',
                KnowledgeImage.status.in_(['ok','ready']),
                KnowledgeImage.revision == KnowledgeSource.revision,
                KnowledgeImage.width >= 200, KnowledgeImage.height >= 120
            ).order_by(KnowledgeImage.width.desc(), KnowledgeImage.id).limit(3)).all()
            for image, source in images:
                provenance = source.provenance or {}
                photo = provenance.get('photo') or {}
                origin = public_url(photo.get('source_url') or provenance.get('source_url') or provenance.get('url'))
                photos.append((names[source.attraction_id],image.data,origin,'kb_photo'))
        attractions = [dict(name=attraction.name,poi_id=attraction.poi_id) for attraction,_ in rows[:8]]
        return photos, attractions


class CityPhotoService:
    def __init__(self, factory=SessionLocal, *, reader=None):
        self.factory = factory
        self.reader = reader or PublicWebReader()
        self.cache = {}
        self.locks = {}
        self.epochs = {}
        self.guard = asyncio.Lock()

    def invalidate(self, city):
        if not city:
            return
        self.cache.pop(city, None)
        self.epochs[city] = self.epochs.get(city, 0) + 1

    async def _lock_for(self, city):
        async with self.guard:
            return self.locks.setdefault(city, asyncio.Lock())

    async def resolve(self, city, region_id=None):
        if not city or '/' in city or len(city) > 100:
            return CityPhoto(city or '')
        lock = await self._lock_for(city)
        while True:
            entry = self.cache.get(city)
            if entry and entry[0] > monotonic():
                if region_id is not None:
                    entry[1].region_id = region_id
                return entry[1]
            async with lock:
                entry = self.cache.get(city)
                if entry and entry[0] > monotonic():
                    if region_id is not None:
                        entry[1].region_id = region_id
                    return entry[1]
                epoch = self.epochs.get(city, 0)
                try:
                    photos, _ = await run_in_threadpool(city_snapshot, city, self.factory)
                except Exception:
                    photos = []
                result = CityPhoto(city)
                result.region_id = region_id
                for name, raw, source, kind in photos:
                    if isinstance(raw, str) and raw.startswith('data:image/'):
                        try:
                            raw = base64.b64decode(raw.split(',', 1)[1], validate=True)
                        except (ValueError, IndexError):
                            raw = b''
                    asset = (await self._attempt(lambda: self._remote_image(raw)) if isinstance(raw, str)
                             else await self._attempt(lambda: asyncio.to_thread(normalized_image, raw)))
                    if self._save(result, asset, name, source, kind):
                        break
                if self.epochs.get(city, 0) != epoch:
                    continue
                self.cache[city] = (monotonic() + TTL_SECONDS, result)
                return result

    def _save(self, result, asset, name, source, kind):
        if asset is None or asset.width < 200 or asset.height < 120:
            return False
        result.attraction_name = name
        result.data = asset.data
        result.revision = sha256(asset.data).hexdigest()[:8]
        result.image_kind = kind
        base = f'/api/v1/city-photos/{quote(result.city, safe="")}/image'
        result.image_source = source or base
        result.image_url = f'{base}?v={result.revision}'
        return True

    async def _attempt(self, call):
        for _ in range(2):
            try:
                async with asyncio.timeout(SOURCE_TIMEOUT):
                    return await call()
            except Exception:
                continue
        return None

    async def _remote_image(self, value):
        safe_https = public_url(value)
        if safe_https:
            return await self.reader.image(safe_https)
        try:
            parsed = urlsplit(value)
            host = parsed.hostname.encode('idna').decode('ascii') if parsed.hostname else ''
            port = parsed.port or 80
            if (parsed.scheme != 'http' or not host or parsed.username or parsed.password
                    or parsed.fragment or port != 80):
                return None
            async with asyncio.timeout(SOURCE_TIMEOUT):
                addresses = await asyncio.get_running_loop().getaddrinfo(host, port, type=0)
            ips = list(dict.fromkeys(row[4][0] for row in addresses))
            if not ips or any(not ipaddress.ip_address(ip).is_global for ip in ips):
                return None
            ip = ips[0]
            authority = f'[{ip}]' if ':' in ip else ip
            target = urlunsplit(parsed._replace(netloc=f'{authority}:{port}'))
            async with httpx.AsyncClient(timeout=SOURCE_TIMEOUT, follow_redirects=False,
                                         trust_env=False) as client:
                async with client.stream('GET', target, headers={'Host':host,'Accept':'image/*',
                        'User-Agent':'TripKit/1.0 image proxy'}) as response:
                    if response.status_code != 200 or not response.headers.get('content-type','').lower().startswith('image/'):
                        return None
                    body=bytearray()
                    async for part in response.aiter_bytes():
                        body.extend(part)
                        if len(body)>6_000_000:
                            return None
            return await asyncio.to_thread(normalized_image, bytes(body))
        except (ValueError, OSError, httpx.HTTPError, TimeoutError):
            return None

def service_for(request):
    if not hasattr(request.app.state, 'city_photos'):
        request.app.state.city_photos = CityPhotoService()
    try:
        request.app.state.event_loop = asyncio.get_running_loop()
    except RuntimeError:
        pass
    return request.app.state.city_photos


def cached_city_photo(request, city):
    service = service_for(request)
    entry = service.cache.get(city)
    if not entry or entry[0] <= monotonic():
        return None
    return entry[1]


def city_photo_fields(request, city):
    photo = cached_city_photo(request, city)
    return dict(image_url=photo.image_url if photo and photo.data else '',
                image_kind=photo.image_kind if photo and photo.data else '',
                image_source=photo.image_source if photo and photo.data else '')


def schedule_city_photo(request, city):
    service = service_for(request)
    entry = service.cache.get(city)
    if entry and entry[0] > monotonic():
        return
    if not hasattr(request.app.state, 'city_photo_tasks'):
        request.app.state.city_photo_tasks = {}
    tasks = request.app.state.city_photo_tasks
    task = tasks.get(city)
    if task and not task.done():
        return

    async def resolve():
        try:
            await service.resolve(city)
        except Exception:
            pass
        finally:
            tasks.pop(city, None)

    tasks[city] = asyncio.create_task(resolve())


def invalidate_city_photos(app_or_state, cities):
    state = getattr(app_or_state, 'state', app_or_state)
    service = getattr(state, 'city_photos', None)
    if not service:
        return
    for city in set(cities or ()):
        service.invalidate(city)
        loop = getattr(state, 'event_loop', None)
        if loop and loop.is_running():
            loop.call_soon_threadsafe(_schedule_city_resolve, state, service, city)


def _schedule_city_resolve(state, service, city):
    if not hasattr(state, 'city_photo_tasks'):
        state.city_photo_tasks = {}
    task = state.city_photo_tasks.get(city)
    if task and not task.done():
        return

    async def resolve():
        try:
            await service.resolve(city)
        except Exception:
            pass
        finally:
            state.city_photo_tasks.pop(city, None)

    state.city_photo_tasks[city] = asyncio.create_task(resolve())


def invalidate_showcase(app_or_state, region_ids):
    state = getattr(app_or_state, 'state', app_or_state)
    service = getattr(state, 'city_photos', None)
    ids = set(region_ids or ())
    if service:
        for city, (_, photo) in tuple(service.cache.items()):
            if photo.region_id in ids:
                service.invalidate(city)
    showcase = getattr(state, 'home_showcase', None)
    if showcase and hasattr(showcase, 'invalidate'):
        showcase.invalidate(ids)
    if showcase and isinstance(getattr(showcase, 'images', None), dict):
        for ident in ids:
            showcase.images.pop(ident, None)


async def prewarm_city_photos(app, city_provider):
    try:
        cities = await run_in_threadpool(city_provider)
        for city in cities:
            try:
                await app.state.city_photos.resolve(city)
            except Exception:
                pass
            await asyncio.sleep(.2)
    except asyncio.CancelledError:
        raise


@router.get('/{city}/image')
async def city_photo_image(city: str, request: Request, v: str = ''):
    service = service_for(request)
    photo = cached_city_photo(request, city) or await service.resolve(city)
    if not photo.data:
        raise HTTPException(404, '照片暂不可用')
    if not v:
        return RedirectResponse(photo.image_url, status_code=307, headers={'Cache-Control':'no-store'})
    if v != photo.revision:
        return RedirectResponse(photo.image_url, status_code=307, headers={'Cache-Control':'no-store'})
    etag = f'"{photo.revision}"'
    headers = {'Cache-Control':'public, max-age=300, must-revalidate',
        'ETag':etag, 'X-Content-Type-Options':'nosniff', 'X-Cache':'HIT'}
    tags = {value.strip().removeprefix('W/').strip('"') for value in request.headers.get('if-none-match', '').split(',')}
    if '*' in tags or photo.revision in tags:
        return Response(status_code=304, headers=headers)
    return Response(photo.data, media_type='image/jpeg', headers=headers)
