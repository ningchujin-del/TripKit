"""Bounded request admission before JSON/multipart parsing; no proxy-header trust.

This process-local guard complements authentication and database admission. A
multi-worker deployment still needs shared edge limits and trusted proxy setup.
"""
import asyncio
from collections import OrderedDict, deque
import json
import socket
from threading import Lock
from time import monotonic
from urllib.parse import urlsplit


class RateLimiter:
    def __init__(self, max_keys=4096):
        self.max_keys = max_keys
        self.entries = OrderedDict()
        self.lock = Lock()

    def allow(self, key, limit, seconds=60):
        now = monotonic()
        with self.lock:
            # LRU bounds attacker-controlled IP/username cardinality.
            queue = self.entries.pop(key, deque())
            while queue and queue[0] <= now-seconds:
                queue.popleft()
            allowed = len(queue) < limit
            if allowed:
                queue.append(now)
            self.entries[key] = queue
            while len(self.entries) > self.max_keys:
                self.entries.popitem(last=False)
            return allowed


def local_hosts(extra=''):
    hosts = {'localhost', '127.0.0.1', '::1', socket.gethostname().lower()}
    try:
        hosts.update(row[4][0].split('%', 1)[0] for row in socket.getaddrinfo(socket.gethostname(), None))
    except OSError:
        pass
    hosts.update(value.strip().lower() for value in extra.split(',') if value.strip() and value.strip() != '*')
    return hosts


class HTTPSecurityMiddleware:
    def __init__(self, app, config):
        self.app, self.config = app, config
        self.hosts = local_hosts(config.security_allowed_hosts)
        self.limiter = RateLimiter()
        self.body_slots = asyncio.Semaphore(16)
        self.streams = {}

    async def reject(self, send, status, message):
        data = json.dumps({'detail': message}, ensure_ascii=False).encode('utf-8')
        await send({'type': 'http.response.start', 'status': status, 'headers': [
            (b'content-type', b'application/json; charset=utf-8'),
            (b'content-length', str(len(data)).encode()), (b'cache-control', b'no-store'),
            (b'x-content-type-options', b'nosniff'), (b'x-frame-options', b'DENY'),
            *(([(b'retry-after', b'60')]) if status == 429 else [])]})
        await send({'type': 'http.response.body', 'body': data})

    async def __call__(self, scope, receive, send):
        if scope['type'] != 'http':
            return await self.app(scope, receive, send)
        path = scope.get('path', '')
        streaming = path.endswith(('/events', '/activity-stream'))
        peer = (scope.get('client') or ('unknown', 0))[0]
        if streaming:
            if self.streams.get(peer, 0) >= 8 or sum(self.streams.values()) >= 128:
                return await self.reject(send, 429, '实时连接数量已达上限')
            self.streams[peer] = self.streams.get(peer, 0)+1
        try:
            return await self.handle(scope, receive, send)
        finally:
            if streaming:
                count = self.streams.get(peer, 1)-1
                if count:
                    self.streams[peer] = count
                else:
                    self.streams.pop(peer, None)

    async def handle(self, scope, receive, send):
        headers = dict(scope.get('headers', []))
        try:
            host = urlsplit('//'+headers.get(b'host', b'').decode('ascii')).hostname
        except (ValueError, UnicodeError):
            host = None
        if not host or host.lower() not in self.hosts:
            return await self.reject(send, 400, '访问主机不在允许列表')
        method, path = scope['method'], scope.get('path', '')
        if method not in ('GET', 'HEAD', 'OPTIONS') and b'origin' in headers:
            try:
                origin = urlsplit(headers[b'origin'].decode('ascii'))
                valid = origin.scheme in ('http', 'https') and origin.hostname in self.hosts and not origin.username and not origin.password
            except (ValueError, UnicodeError):
                valid = False
            if not valid:
                return await self.reject(send, 403, '不允许的跨站请求')
        peer = (scope.get('client') or ('unknown', 0))[0]
        # Never key admission on arbitrary forwarded headers (the launcher trusts loopback only).
        bucket = 'auth' if path in ('/api/auth/login', '/api/auth/register') else 'map' if path.startswith('/_AMapService/') else 'api'
        if not self.limiter.allow((peer, bucket), {'auth': 30, 'map': 90, 'api': 600}[bucket]):
            return await self.reject(send, 429, '请求过于频繁，请稍后重试')
        if path == '/api/maps/amap/itinerary' and method == 'POST':
            if not self.limiter.allow((peer, 'route-query'), 20):
                return await self.reject(send, 429, '路线查询过于频繁，请稍后重试')

        async def secure_send(message):
            if message['type'] == 'http.response.start':
                result = list(message.get('headers', []))
                names = {key.lower() for key, _ in result}
                for key, value in ((b'x-content-type-options', b'nosniff'), (b'x-frame-options', b'DENY'),
                        (b'referrer-policy', b'no-referrer')):
                    if key not in names:
                        result.append((key, value))
                if b'authorization' in headers and b'cache-control' not in names:
                    result.append((b'cache-control', b'private, no-store'))
                message = {**message, 'headers': result}
            await send(message)

        if method in ('GET', 'HEAD', 'OPTIONS'):
            return await self.app(scope, receive, secure_send)
        uploaded = False
        try:
            lengths = [v for k, v in scope['headers'] if k.lower() == b'content-length']
            if len(lengths) > 1 or lengths and not lengths[0].isdigit():
                return await self.reject(send, 400, '请求长度无效')
            if lengths and int(lengths[0]) > self.config.security_max_body_bytes:
                return await self.reject(send, 413, '请求内容过大')
            if self.body_slots.locked():
                return await self.reject(send, 429, '上传请求较多，请稍后重试')
            async with self.body_slots:
                parts, size = [], 0
                async with asyncio.timeout(30):
                    while True:
                        message = await receive()
                        if message['type'] == 'http.disconnect':
                            return
                        block = message.get('body', b'')
                        size += len(block)
                        if size > self.config.security_max_body_bytes:
                            return await self.reject(send, 413, '请求内容过大')
                        parts.append(block)
                        if not message.get('more_body'):
                            break
                body = b''.join(parts)
                uploaded = True
            delivered = False

            async def buffered_receive():
                nonlocal delivered
                if not delivered:
                    delivered = True
                    return {'type': 'http.request', 'body': body, 'more_body': False}
                return await receive()

            return await self.app(scope, buffered_receive, secure_send)
        except TimeoutError:
            if uploaded:
                raise  # Application timeouts are not incomplete-upload responses.
            return await self.reject(send, 408, '请求上传超时')
