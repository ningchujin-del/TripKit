"""Public catalog cover URLs and bounded thumbnails of administrator uploads."""
import base64
import hashlib
import io
import warnings
from collections import OrderedDict
from threading import Lock

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from fastapi.responses import RedirectResponse
from PIL import Image, ImageOps
from sqlalchemy import select
from sqlalchemy.orm import Session
from typing import Literal

from app.db.session import get_db
from app.models.attraction import Attraction
from app.models.destination import Destination
from app.services.destination_catalog import ready_destination_ids

router = APIRouter(prefix='/api/public', tags=['public attraction media'])


def cover_version(raw):
    return hashlib.sha256(raw.encode()).hexdigest()[:16]


def cover_fields(ident, raw, size='card'):
    if not raw:
        return dict(cover_image='', image_source='', image_kind='illustration')
    source = f'/api/public/attractions/{ident}/cover'
    # Preserve catalog-approved remote covers. Inline uploads travel separately as
    # cacheable binary images, never megabytes of base64 inside catalog JSON.
    url = f'{source}?v={cover_version(raw)}&size={size}' if raw.startswith('data:image/') else raw
    return dict(cover_image=url, image_source=source if raw.startswith('data:image/') else raw,
                image_kind='admin_cover')


@router.get('/attraction-cards')
def attraction_cards(city: str = Query(min_length=1, max_length=100),
                     limit: int = Query(3, ge=1, le=12), db: Session = Depends(get_db)):
    rows = db.execute(select(Attraction.id, Attraction.name, Attraction.category, Attraction.level,
        Attraction.cover_image, Destination.city).join(Destination).where(
        Destination.id.in_(ready_destination_ids(db)), Destination.city == city,
        Attraction.managed_by_id.is_not(None)).order_by(
            (Attraction.cover_image.is_not(None) & (Attraction.cover_image != '')).desc(),
            Attraction.cover_image.startswith('data:image/').desc(),
            Attraction.id).limit(limit))
    return [dict(id=row.id, name=row.name, city=row.city, category=row.category, level=row.level,
                 **cover_fields(row.id, row.cover_image)) for row in rows]


# Store only rendered bytes, never the multi-megabyte source or a DB session.
# 64 thumbnails/full previews keep the cache bounded on the small cloud host.
_images = OrderedDict()
_images_lock = Lock()


def render_cover(raw, size):
    version = cover_version(raw)
    key = (version, size)
    with _images_lock:
        if key in _images:
            _images.move_to_end(key)
            return _images[key]
    try:
        if len(raw) > 8_000_000:
            return None
        data = base64.b64decode(raw.split(',', 1)[1], validate=True)
        with warnings.catch_warnings():
            warnings.simplefilter('error', Image.DecompressionBombWarning)
            with Image.open(io.BytesIO(data), formats=['JPEG', 'PNG', 'WEBP']) as image:
                if image.width * image.height > 16_000_000:
                    return None
                image = ImageOps.exif_transpose(image)
                image.thumbnail((640, 480) if size == 'card' else (1280, 1280))
                if image.mode in ('RGBA', 'LA') or 'transparency' in image.info:
                    rgba = image.convert('RGBA')
                    image = Image.new('RGB', rgba.size, 'white')
                    image.paste(rgba, mask=rgba.getchannel('A'))
                else:
                    image = image.convert('RGB')
                out = io.BytesIO()
                image.save(out, 'JPEG', quality=76 if size == 'card' else 86, optimize=True)
                result = out.getvalue()
    except (ValueError, IndexError, OSError, Image.DecompressionBombWarning, Image.DecompressionBombError):
        return None
    with _images_lock:
        _images[key] = result
        _images.move_to_end(key)
        while len(_images) > 64:
            _images.popitem(last=False)
    return result


@router.get('/attractions/{attraction_id}/cover')
def attraction_cover(attraction_id: int, request: Request, v: str = '',
                     size: Literal['card', 'detail'] = 'card', db: Session = Depends(get_db)):
    # Check current public visibility before consulting any cache/conditional request.
    row = db.execute(select(Attraction.cover_image).join(Destination).where(
        Attraction.id == attraction_id, Attraction.managed_by_id.is_not(None),
        Destination.id.in_(ready_destination_ids(db)))).first()
    raw = row[0] if row else ''
    if not raw or not raw.startswith('data:image/'):
        raise HTTPException(404, '景点照片暂不可用')
    version = cover_version(raw)
    if v and v != version:
        return RedirectResponse(cover_fields(attraction_id, raw, size)['cover_image'], status_code=307,
                                headers={'Cache-Control': 'no-store'})
    etag = f'"{version}-{size}"'
    headers = {'Cache-Control': 'public, max-age=300, must-revalidate', 'ETag': etag,
               'X-Content-Type-Options': 'nosniff'}
    tags = {tag.strip().removeprefix('W/').strip('"') for tag in
            request.headers.get('if-none-match', '').split(',')}
    if '*' in tags or etag.strip('"') in tags:
        return Response(status_code=304, headers=headers)
    data = render_cover(raw, size)
    if data is None:
        raise HTTPException(404, '景点照片暂不可用')
    return Response(data, media_type='image/jpeg', headers=headers)
