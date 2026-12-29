import asyncio
import base64
import hashlib
import io
import re
from datetime import UTC, datetime, timedelta
from PIL import Image
from sqlalchemy import select
from app.agents.tools.public_web import PublicWebReader
from app.agents.tools.scenic_photos import ScenicPhotoSearch
from app.agents.tools.web_search import TourismWebSearchTool
from app.agents.tools.video_metadata import public_url
from app.models.scenic_evidence import ToolScenicEvidence


class GuideMediaService:
    def __init__(self, factory, config, *, photos=None, search=None, reader=None, gateway=None):
        self.factory = factory
        self.gateway = gateway
        self.photos = photos or ScenicPhotoSearch(config)
        self.search = search or TourismWebSearchTool(config)
        self.reader = reader or PublicWebReader()

    async def enrich(self, plan):
        city = plan['requirements']['destination']
        stops = [stop for day in plan.get('days', []) for stop in day.get('stops', [])]
        accommodation = plan.get('accommodation') or {}
        hotel = (accommodation.get('price_calculation') or {}).get('hotel_name')
        restaurants = (plan.get('foodAdvice') or {}).get('restaurants') or []
        dish = next((dish for row in restaurants if row.get('signature_dishes_source') == 'verified_menu'
                     for dish in row.get('signature_dishes', []) if dish), '')
        requests = [('scenic', stops[0]['name'] if stops else city+'景点',
                     [stop for stop in stops if stop.get('image') and stop.get('imageKind') in
                      ('admin_cover', 'tourist_photo', 'kb_photo')]),
                    ('hotel', hotel or city+'酒店', []),
                    ('food', dish or city+'特色美食', [])]
        media = {}
        async def one(kind, name, existing):
            try:
                async with asyncio.timeout(55):
                    media[kind] = await self._find(city, kind, name, existing)
            except Exception:
                media[kind] = None
            if not media[kind] and kind in ('hotel', 'food'):
                try:
                    media[kind] = self._city_reference(city, kind)
                except Exception:
                    pass
        await asyncio.gather(*(one(*request) for request in requests))
        return {key: value for key, value in media.items() if value}

    async def _find(self, city, kind, name, existing):
        if kind == 'scenic':
            # Scenic images are limited to persisted database and approved-photo sources.
            for stop in existing:
                photo = stop.get('photo') or {}
                source = photo.get('source_url') or stop.get('imageSource') or ''
                if stop.get('imageKind') in ('admin_cover', 'tourist_photo', 'kb_photo') and source:
                    return {**photo, 'category': kind, 'name': stop['name'], 'city': city,
                        'url': stop['image'], 'source_url': source,
                        'reference': False, 'image_kind': stop.get('imageKind')}
            return None
        for stop in existing[:2]:
            photo = stop.get('photo') or {}
            original = photo.get('source_url') or stop.get('imageSource') or ''
            if (stop.get('imageKind') == 'kb_photo' and stop['image'].startswith('data:image/jpeg;base64,')
                    and re.fullmatch(r'/api/(?:admin/knowledge/\d+/images/\d+|community/contributions/\d+)', original)):
                return {**photo, 'category': kind, 'name': stop['name'], 'city': city, 'url': stop['image'],
                        'source_url': original, 'caption': stop['name'], 'reference': False}
        key = 'media-'+hashlib.sha256(f'{city}|{kind}|{name}'.encode()).hexdigest()[:30]
        with self.factory() as db:
            saved = db.get(ToolScenicEvidence, key)
            if saved and saved.evidence.get('kind') == 'guide_media':
                stamp = datetime.fromisoformat(saved.facts['fetched_at'])
                if stamp > datetime.now(UTC)-timedelta(days=7):
                    return saved.facts
        for stop in existing[:2]:
            original = (stop.get('photo') or {}).get('source_url') or stop.get('imageSource') or stop.get('sourceUrl') or ''
            source = public_url(original)
            if source and (public_url(stop.get('image')) or str(stop.get('image', '')).startswith('data:image/')):
                result = await self._save_candidate(city, kind, stop['name'],
                    {'url': stop['image'], 'source_url': source, 'caption': stop['name']}, key)
                if result:
                    return result
        generic = name in (city+'酒店', city+'特色美食', city+'景点')
        candidates = await self.photos.candidates(city, name, category=kind if generic else '')
        for candidate in candidates[:3]:
            result = await self._save_candidate(city, kind, name, candidate, key, generic=generic)
            if result:
                return result
        report = await self.search.search(city, (), name+' 图片')
        for row in report.get('results', [])[:2]:
            if name not in row.get('title', '')+row.get('excerpt', ''):
                continue
            try:
                page = await self.reader.page(row['url'])
                if name not in page['text'] or city.removesuffix('市') not in page['text']:
                    continue
                for url in page.get('images', [])[:2]:
                    result = await self._save_candidate(city, kind, name,
                        {'url': url, 'source_url': page['url'], 'caption': name}, key, generic=generic)
                    if result:
                        return result
            except Exception:
                continue
        if not generic:
            term = {'scenic': city+'景点', 'hotel': city+'酒店', 'food': city+'特色美食'}[kind]
            for candidate in (await self.photos.candidates(city, term, category=kind))[:2]:
                result = await self._save_candidate(city, kind, term, candidate, key, generic=True)
                if result:
                    return result
        if self.gateway:
            from app.services.amap_service import AMapService
            query = name if not generic else {'scenic': '旅游景点', 'hotel': '酒店', 'food': '本地特色餐厅'}[kind]
            report = await AMapService(self.gateway).locate_attraction(city, query)
            for point in report.get('candidates', [])[:2]:
                if not generic and point['name'] != name:
                    continue
                candidate = await self.photos.poi_photo(city, point['name'], point['poi_id'])
                if candidate:
                    result = await self._save_candidate(city, kind, point['name'], candidate, key, generic=generic)
                    if result:
                        return result
        return None

    def _city_reference(self, city, kind):
        cutoff = (datetime.now(UTC) - timedelta(days=7)).isoformat()
        fetched_at = ToolScenicEvidence.facts['fetched_at'].as_string()
        with self.factory() as db:
            photo = db.scalar(select(ToolScenicEvidence.facts).where(
                ToolScenicEvidence.city == city,
                ToolScenicEvidence.evidence['kind'].as_string() == 'guide_media',
                ToolScenicEvidence.facts['category'].as_string() == kind,
                fetched_at >= cutoff,
            ).order_by(fetched_at.desc()).limit(1))
        return dict(photo, reference=True) if photo and public_url(photo.get('source_url')) else None

    async def _save_candidate(self, city, kind, name, candidate, key, *, generic=False):
        source = public_url(candidate.get('source_url'))
        if not source:
            return None
        try:
            if candidate['url'].startswith('data:image/'):
                raw = base64.b64decode(candidate['url'].split(',', 1)[1], validate=True)
                if len(raw) > 6_000_000:
                    return None
            else:
                asset = await self.reader.image(candidate['url'])
                raw = asset.data
            data = await asyncio.to_thread(_thumbnail, raw)
        except Exception:
            return None
        result = {'id': key, 'category': kind, 'name': name, 'city': city,
            'url': 'data:image/jpeg;base64,'+base64.b64encode(data).decode(),
            'source_url': source, 'caption': candidate.get('caption', name)[:180],
            'reference': generic, 'fetched_at': datetime.now(UTC).isoformat()}
        with self.factory() as db:
            db.merge(ToolScenicEvidence(id=key, city=city, facts=result,
                evidence={'kind': 'guide_media', 'source_url': source, 'subject': name}))
            db.commit()
        return result


def _thumbnail(data):
    with Image.open(io.BytesIO(data), formats=['JPEG', 'PNG', 'WEBP']) as image:
        if image.width*image.height > 16_000_000 or image.width < 200 or image.height < 120:
            raise ValueError('图片尺寸不适合攻略')
        image = image.convert('RGB')
        image.thumbnail((640, 480))
        output = io.BytesIO()
        image.save(output, 'JPEG', quality=78, optimize=True)
        return output.getvalue()
