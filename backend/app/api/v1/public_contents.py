"""SSE contains only the same published rows as the public catalog."""
import asyncio

from fastapi import APIRouter, Request
from fastapi.responses import StreamingResponse

router = APIRouter(prefix='/api/public/local-contents', tags=['public announcements'])


@router.get('/events')
async def content_events(request: Request):
    feed = request.app.state.public_content_feed

    async def messages():
        queue = asyncio.Queue(maxsize=1)
        feed.subscribers.add(queue)
        previous = None
        try:
            yield 'retry: 2000\n\n'
            while not await request.is_disconnected():
                if feed.revision != previous:
                    previous = feed.revision
                    yield f'event: local-contents\nid: {previous}\ndata: {feed.snapshot}\n\n'
                try:
                    await asyncio.wait_for(queue.get(), timeout=15)
                except TimeoutError:
                    yield ': heartbeat\n\n'
        finally:
            feed.subscribers.discard(queue)

    return StreamingResponse(messages(), media_type='text/event-stream', headers={
        'Cache-Control': 'no-cache, no-transform', 'X-Accel-Buffering': 'no'})
