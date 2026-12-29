"""Bounded bitmap cache and connection reuse for the authenticated map proxy."""
import asyncio
import io
from collections import OrderedDict
from hashlib import sha256
from time import monotonic

import httpx
from PIL import Image


def center_crop(content, width, height, vertical_padding):
    """Keep exactly the requested geographic extent from an overscanned image."""
    try:
        with Image.open(io.BytesIO(content)) as original:
            if original.size != (width, height + 2*vertical_padding):
                raise ValueError('map image size mismatch')
            cropped = original.crop((0, vertical_padding, width, vertical_padding+height))
            output = io.BytesIO()
            cropped.save(output, format='PNG')
            return output.getvalue()
    except OSError:
        raise ValueError('map image invalid') from None


class AMapStaticService:
    def __init__(self, request_interval=0.4):
        self.client = None
        self.cache = OrderedDict()
        self.pending = {}
        self.bytes = 0
        self.slots = asyncio.Semaphore(4)
        self.request_interval = request_interval
        self.start_lock = asyncio.Lock()
        self.next_start = 0

    async def get(self, key, lng, lat, zoom, width, height, *, cache_ttl=300, vertical_padding=0):
        # Provider credentials stay out of cache keys and responses. The key
        # fingerprint prevents reuse after changing the configured provider key.
        identity = (sha256(key.encode()).digest(), f'{lng:.6f},{lat:.6f}', zoom, width, height, vertical_padding)
        cached = self.cache.get(identity)
        if cached and monotonic()-cached[0] < cache_ttl:
            self.cache.move_to_end(identity)
            return cached[1], cached[2]
        task = self.pending.get(identity)
        if task is None:
            if len(self.pending) >= 32:
                raise ValueError('map busy')
            task = asyncio.create_task(self._fetch(identity, key))
            self.pending[identity] = task
            def finished(done):
                self.pending.pop(identity, None)
                # A disconnected caller may no longer be awaiting this task.
                if not done.cancelled():
                    done.exception()
            task.add_done_callback(finished)
        return await asyncio.shield(task)

    async def _fetch(self, identity, key):
        async with self.slots:
            if self.client is None:
                self.client = httpx.AsyncClient(timeout=15, follow_redirects=False,
                    limits=httpx.Limits(max_connections=8, max_keepalive_connections=4))
            _, location, zoom, width, height, vertical_padding = identity
            # A cold viewport and its ring can exceed a Web Service key's QPS.
            # Pace upstream starts globally, while reusing keep-alive connections.
            for attempt in range(3):
                async with self.start_lock:
                    pause = self.next_start - monotonic()
                    if pause > 0:
                        await asyncio.sleep(pause)
                    self.next_start = monotonic() + self.request_interval
                response = await self.client.get('https://restapi.amap.com/v3/staticmap',
                    params=dict(key=key, location=location, zoom=zoom, size=f'{width}*{height+2*vertical_padding}', scale=1))
                throttled = response.status_code == 429
                if 'json' in response.headers.get('content-type', ''):
                    try:
                        info = str(response.json().get('info', ''))
                        throttled |= 'QPS' in info or 'TOO_FREQUENT' in info
                    except (ValueError, AttributeError):
                        pass
                if not throttled or attempt == 2:
                    break
                await asyncio.sleep(0.6 * (attempt+1))
        media_type = response.headers.get('content-type', '').split(';')[0]
        if response.status_code != 200 or media_type not in ('image/png', 'image/jpeg'):
            raise ValueError('map unavailable')
        content = response.content
        if vertical_padding:
            # Symmetric overscan preserves the camera centre and pixel scale.
            # Crop before caching so repeated tile-edge decorations never appear.
            content = await asyncio.to_thread(center_crop, content, width, height, vertical_padding)
            media_type = 'image/png'
        old = self.cache.pop(identity, None)
        if old:
            self.bytes -= len(old[1])
        self.cache[identity] = (monotonic(), content, media_type)
        self.bytes += len(content)
        while len(self.cache) > 64 or self.bytes > 32*1024*1024:
            _, removed = self.cache.popitem(last=False)
            self.bytes -= len(removed[1])
        return content, media_type

    async def close(self):
        tasks = list(self.pending.values())
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        if self.client is not None:
            await self.client.aclose()
        self.cache.clear()
        self.bytes = 0
