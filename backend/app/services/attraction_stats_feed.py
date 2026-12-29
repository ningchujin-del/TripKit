"""Commit notifications shared across workers; private rows stay request-scoped."""
import asyncio
import json
from datetime import UTC, datetime

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import StreamingResponse
from fastapi.security import HTTPAuthorizationCredentials
from sqlalchemy.orm import Session

from app.api.v1.access_resources import attraction_stats
from app.db.session import get_db
from app.rbac import current_user, permissions, region_for, require
from app.services.public_content_feed import PublicContentFeed

router = APIRouter(prefix='/api/admin/attraction-stats', tags=['attraction statistics'])


class AttractionStatsFeed(PublicContentFeed):
    channel = 'tripkit_attraction_stats'
    table = 'tourism_behaviors'

    async def refresh(self):
        # Coalesce bursts without retaining any personal or cross-region statistics.
        for queue in tuple(self.subscribers):
            if not queue.full():
                queue.put_nowait(True)


def scope_identity(db, user):
    return ('all',) if 'scope.all' in permissions(user) else ('region', region_for(db, user))


def snapshot_reader(bind, token, scope):
    def read():
        # Do not hold a transaction or a pooled connection for the SSE lifetime.
        with Session(bind) as db:
            user = current_user(HTTPAuthorizationCredentials(scheme='Bearer', credentials=token), db)
            require('stats.read')(user)
            if scope_identity(db, user) != scope:
                raise HTTPException(403, '授权地区已变更，请刷新页面')
            return attraction_stats(user=user, db=db)
    return read


async def stats_messages(request, feed, read, *, heartbeat=15, lifetime=600, debounce=.15):
    queue = asyncio.Queue(maxsize=1)
    feed.subscribers.add(queue)
    previous = None
    deadline = asyncio.get_running_loop().time() + lifetime
    try:
        yield 'retry: 2000\n\n'
        while asyncio.get_running_loop().time() < deadline:
            if await request.is_disconnected():
                return
            try:
                items = await asyncio.to_thread(read)
            except HTTPException:
                yield 'event: revoked\ndata: {}\n\n'
                return
            serialized = json.dumps(items, ensure_ascii=False, separators=(',', ':'))
            if serialized != previous:
                previous = serialized
                payload = json.dumps(dict(items=items, synced_at=datetime.now(UTC).isoformat()),
                                     ensure_ascii=False, separators=(',', ':'))
                yield f'event: stats\ndata: {payload}\n\n'
            else:
                yield ': heartbeat\n\n'
            try:
                await asyncio.wait_for(queue.get(), timeout=heartbeat)
                # Absorb bursts of views/favorites; snapshots always read committed truth.
                await asyncio.sleep(debounce)
            except TimeoutError:
                pass
    finally:
        feed.subscribers.discard(queue)


@router.get('/events')
async def stats_events(request: Request, user=Depends(require('stats.read')), db: Session = Depends(get_db)):
    read = snapshot_reader(db.get_bind(), request.headers.get('Authorization', '').partition(' ')[2],
                           scope_identity(db, user))
    db.close()
    return StreamingResponse(stats_messages(request, request.app.state.attraction_stats_feed, read),
        media_type='text/event-stream', headers={'Cache-Control': 'no-store, no-transform',
                                                'X-Accel-Buffering': 'no'})
