"""读取运营人员批准的结构化公告源，以实际公告作为事件依据。"""
import asyncio
from datetime import UTC, datetime, timedelta
from urllib.parse import urlsplit
import httpx
from app.agents.schemas.travel_events import EventFeedResult, TravelEvent


class TravelEventTools:
    def __init__(self, urls=(), *, source_hosts=(), max_age_hours=24, transport=None):
        self.urls = list(urls)
        self.source_hosts = {host.lower() for host in source_hosts}
        self.max_age_hours = max_age_hours
        self.transport = transport

    @classmethod
    def from_config(cls, config):
        return cls([url.strip() for url in config.travel_event_feed_urls.split(',') if url.strip()],
            source_hosts=[host.strip() for host in config.travel_event_source_hosts.split(',') if host.strip()],
            max_age_hours=config.travel_event_max_age_hours)

    async def query(self, requirements):
        now = datetime.now(UTC)
        if not self.urls:
            return EventFeedResult(status='not_configured', checked_at=now,
                notice='尚未配置景区、交通及官方预警公告订阅源；无法确认是否存在临时事件。')
        results = await asyncio.gather(*(self._feed(url, requirements, now) for url in self.urls))
        sources = [result[0] for result in results]
        accepted = {}
        for _, rows in results:
            for event in rows:
                key = (event.publisher, event.event_id)
                if key not in accepted or event.updated_at > accepted[key].updated_at:
                    accepted[key] = event
        complete = sum(source['status'] == 'available' for source in sources)
        usable = sum(source['status'] in ('available', 'partial') for source in sources)
        return EventFeedResult(status='available' if complete == len(sources) else 'partial' if usable else 'unavailable',
            checked_at=now, events=list(accepted.values())[:500], sources=sources,
            notice='只反映当前订阅源有效且范围匹配的公告；未发现公告不代表没有突发事件。')

    async def _feed(self, url, requirements, now):
        try:
            parsed = urlsplit(url)
        except ValueError:
            return {'host': '', 'checked_at': now.isoformat(), 'status': 'unavailable',
                    'rejected': 0, 'notice': '订阅地址格式无效。'}, []
        source = {'host': parsed.hostname or '', 'checked_at': now.isoformat(), 'status': 'unavailable', 'rejected': 0}
        if parsed.scheme != 'https' or not parsed.hostname or parsed.username or parsed.password or parsed.fragment:
            source['notice'] = '订阅地址无效，需要服务端配置 HTTPS 地址。'
            return source, []
        hosts = self.source_hosts or {parsed.hostname.lower()}
        try:
            async with httpx.AsyncClient(timeout=10, transport=self.transport, follow_redirects=False) as client:
                # 流式读取时限制响应大小，避免异常数据源撑大图检查点。
                async with client.stream('GET', url, params={'region': requirements['destination']}) as response:
                    response.raise_for_status()
                    data = bytearray()
                    async for chunk in response.aiter_bytes():
                        data.extend(chunk)
                        if len(data) > 2_000_000:
                            raise ValueError('oversized feed')
                import json
                body = json.loads(data)
            rows = body['events']
            if not isinstance(rows, list) or len(rows) > 500:
                raise ValueError('invalid feed structure')
            accepted = []
            for raw in rows:
                try:
                    event = TravelEvent.model_validate(raw)
                    source_url = urlsplit(event.source_url)
                    if (source_url.scheme != 'https' or (source_url.hostname or '').lower() not in hosts
                            or source_url.username or source_url.password or source_url.fragment):
                        raise ValueError('unapproved publisher')
                    if event.updated_at > now+timedelta(minutes=5) or event.updated_at < now-timedelta(hours=self.max_age_hours):
                        raise ValueError('stale or future notice')
                    if event.region != requirements['destination']:
                        continue
                    accepted.append(event)
                except (ValueError, TypeError):
                    source['rejected'] += 1
            source['status'] = 'partial' if source['rejected'] else 'available'
            source['notice'] = '部分公告未通过来源或时间校验。' if source['rejected'] else '订阅查询完成。'
            return source, accepted
        except (httpx.HTTPError, ValueError, KeyError, TypeError):
            source['notice'] = '订阅不可用或返回数据无效，未推测突发事件。'
            return source, []
