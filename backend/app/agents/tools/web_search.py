"""使用公开搜索结果中的真实视频链接。"""
import re
import json
import xml.etree.ElementTree as ET
from html.parser import HTMLParser
from datetime import UTC, datetime
from urllib.parse import urlsplit, parse_qs, unquote
import httpx


async def bing_get(client, path, params, *, headers=None):
    url = 'https://cn.bing.com'+path
    for _ in range(3):
        response = await client.get(url, params=params, headers=headers)
        if response.status_code not in (301, 302, 303, 307, 308):
            return response
        target = response.headers.get('location', '')
        parsed = urlsplit(target)
        if (parsed.scheme != 'https' or parsed.hostname not in ('www.bing.com', 'cn.bing.com')
                or parsed.username or parsed.password or parsed.port not in (None, 443)):
            return response
        url, params = target, None
    return response


def douyin_url(value):
    try:
        parsed = urlsplit(value)
        if parsed.scheme == 'https' and parsed.hostname in ('www.douyin.com', 'v.douyin.com') and not parsed.username and not parsed.password:
            if parsed.hostname == 'v.douyin.com' or re.fullmatch(r'/video/\d+/?', parsed.path):
                return value
    except (ValueError, TypeError):
        pass
    return ''


class VideoSearchTool:
    """通过 Bing RSS 在限定查询次数内搜索，读取范围仅限搜索结果。"""
    def __init__(self, transport=None, config=None):
        self.transport = transport
        self.config = config

    async def search(self, city, interests=(), requested=''):
        query = f'site:www.douyin.com/video/ {city} 景点 旅游 '+(' '.join(interests)[:100])+' '+requested[:100]
        report = dict(status='unavailable', source='Bing', query=query,
            fetched_at=datetime.now(UTC).isoformat(), results=[], notice='搜索暂时不可用；不生成虚构视频链接')
        if self.config and self.config.web_search_provider == 'tavily':
            return await self._api_search(query, city, report)
        try:
            async with httpx.AsyncClient(timeout=12, follow_redirects=False, transport=self.transport) as client:
                response = await client.get('https://www.bing.com/search', params={'q': query, 'format': 'rss'},
                    headers={'User-Agent': 'TripKit/1.0 tourism research'})
                response.raise_for_status()
            if len(response.content) > 1_000_000 or b'<!DOCTYPE' in response.content or b'<!ENTITY' in response.content:
                return report
            root = ET.fromstring(response.content)
            seen = set()
            for item in root.findall('./channel/item'):
                link = douyin_url(item.findtext('link') or '')
                title, excerpt = item.findtext('title') or '', item.findtext('description') or ''
                # 搜索服务可能忽略 site: 限制，仍须检查返回值是否是实际的公开视频 URL。
                if not link or link in seen or city.removesuffix('市') not in title+excerpt:
                    continue
                seen.add(link)
                report['results'].append(dict(url=link, title=title[:300], excerpt=excerpt[:1000]))
                if len(report['results']) >= 3:
                    break
            if not report['results']:
                report = await self._video_index(query, city, report)
            if not report['results']:
                report = await self._fallback(query, city, report)
            report.update(status='available' if report['results'] else 'no_result',
                notice=f'搜索到 {len(report["results"])} 条目的地相关视频；内容与地点仍需核验' if report['results'] else '搜索引擎未返回可核验的同城视频，不补造链接')
        except (httpx.HTTPError, ET.ParseError, ValueError):
            report = await self._fallback(query, city, report)
            if report['results']:
                report.update(status='available', notice=f'搜索到 {len(report["results"])} 条目的地相关视频；内容与地点仍需核验')
        return report

    async def _api_search(self, query, city, report):
        report['source'] = 'Tavily'
        token = self.config.web_search_api_key.get_secret_value()
        if not token:
            report.update(status='not_configured',notice='搜索 API 尚未配置密钥；不会复用模型或 MCP 密钥')
            return report
        try:
            async with httpx.AsyncClient(timeout=15, follow_redirects=False, transport=self.transport) as client:
                response = await client.post('https://api.tavily.com/search',
                    headers={'Authorization':'Bearer '+token},
                    json={'query':query,'include_domains':['douyin.com'],'max_results':8,'include_answer':False})
                response.raise_for_status()
            body = response.json()
            if not isinstance(body, dict) or not isinstance(body.get('results'), list):
                report['notice'] = '搜索 API 返回结构无法确认，未提取视频链接'
                return report
            for item in body['results'][:20]:
                if not isinstance(item,dict):
                    continue
                url=douyin_url(item.get('url',''))
                title,excerpt=str(item.get('title') or ''),str(item.get('content') or '')
                if url and city.removesuffix('市') in title+excerpt and not any(r['url']==url for r in report['results']):
                    report['results'].append(dict(url=url,title=title[:300],excerpt=excerpt[:1000]))
            report.update(status='available' if report['results'] else 'no_result',
                notice=f'搜索 API 返回 {len(report["results"])} 个相关视频，需继续解析内容与核验地点')
        except (httpx.HTTPError,ValueError,TypeError):
            report.update(notice='搜索 API 查询失败，未取得可核验链接')
        return report

    async def _video_index(self, query, city, report):
        # 视频索引的 m 属性包含实际结果元数据，应解码读取视频链接。
        class Results(HTMLParser):
            def __init__(self):
                super().__init__();self.rows=[]
            def handle_starttag(self, tag, attrs):
                raw=dict(attrs).get('m')
                if not raw:
                    return
                try:
                    item=json.loads(raw)
                    url=douyin_url(item.get('purl') or item.get('url') or '')
                    title=str(item.get('t') or item.get('title') or '')
                    if url and city.removesuffix('市') in title:
                        self.rows.append(dict(url=url,title=title[:300],excerpt=''))
                except (ValueError,TypeError,AttributeError):
                    pass
        try:
            async with httpx.AsyncClient(timeout=10,follow_redirects=False,transport=self.transport) as client:
                response=await client.get('https://www.bing.com/videos/search',params={'q':query})
                response.raise_for_status()
            if len(response.content) < 1_000_000:
                parser=Results();parser.feed(response.text)
                if parser.rows:
                    report.update(source='Bing Video',results=list({row['url']:row for row in parser.rows}.values())[:3])
        except (httpx.HTTPError,ValueError):
            pass
        return report

    async def _fallback(self, query, city, report):
        class Results(HTMLParser):
            def __init__(self):
                super().__init__(); self.rows=[]; self.current=None
            def handle_starttag(self, tag, attrs):
                attrs=dict(attrs)
                if tag == 'a' and 'result__a' in attrs.get('class', ''):
                    href=attrs.get('href','')
                    target=parse_qs(urlsplit(href).query).get('uddg',[href])[0]
                    self.current={'url':douyin_url(unquote(target)), 'title':'', 'excerpt':''}
            def handle_data(self, text):
                if self.current is not None:
                    self.current['title']+=text
            def handle_endtag(self, tag):
                if tag=='a' and self.current is not None:
                    if self.current['url'] and city.removesuffix('市') in self.current['title']:
                        self.rows.append(self.current)
                    self.current=None
        try:
            async with httpx.AsyncClient(timeout=12, follow_redirects=False, transport=self.transport) as client:
                response=await client.get('https://html.duckduckgo.com/html/',params={'q':query})
                response.raise_for_status()
            if len(response.content)>1_000_000:
                return report
            parser=Results(); parser.feed(response.text)
            if parser.rows:
                report.update(source='DuckDuckGo',results=parser.rows[:3])
        except (httpx.HTTPError, ValueError):
            pass
        return report


class TourismWebSearchTool:
    """搜索摘要仅作为资料来源。"""
    def __init__(self, config, transport=None):
        self.config, self.transport = config, transport

    async def search(self, city, interests=(), requested=''):
        from .video_metadata import public_url
        from html import unescape
        topic = '' if requested else '旅游 景点'
        query = f'{city} {topic} '+(' '.join(interests)[:80])+' '+requested[:160]
        result = dict(status='unavailable', source='Bing', query=query, results=[],
                      fetched_at=datetime.now(UTC).isoformat(), notice='未取得可引用的景点搜索结果')
        try:
            async with httpx.AsyncClient(timeout=12, follow_redirects=False, transport=self.transport) as client:
                if self.config.web_search_provider == 'tavily':
                    key = self.config.web_search_api_key.get_secret_value()
                    if not key:
                        result.update(status='not_configured', notice='搜索服务未配置，保留其他工具检索结果')
                        return result
                    response = await client.post('https://api.tavily.com/search',
                        headers={'Authorization': 'Bearer '+key}, json={
                            'query': query, 'max_results': 6, 'include_answer': False})
                    response.raise_for_status()
                    result['source'] = 'Tavily'
                    rows = response.json().get('results', [])
                else:
                    response = await bing_get(client, '/search',
                        {'q': query, 'format': 'rss'}, headers={'User-Agent': 'TripKit/1.0 tourism research'})
                    response.raise_for_status()
                    if len(response.content) > 1_000_000 or b'<!DOCTYPE' in response.content or b'<!ENTITY' in response.content:
                        return result
                    root = ET.fromstring(response.content)
                    rows = [dict(url=item.findtext('link'), title=item.findtext('title'),
                                 content=item.findtext('description')) for item in root.findall('./channel/item')]
                seen = set()
                for row in rows[:20]:
                    if not isinstance(row, dict):
                        continue
                    link = public_url(row.get('url'))
                    title = unescape(re.sub(r'<[^>]+>', '', str(row.get('title') or '')))[:300]
                    excerpt = unescape(re.sub(r'<[^>]+>', '', str(row.get('content') or '')))[:1800]
                    if not link or link in seen or city.removesuffix('市') not in title+excerpt:
                        continue
                    seen.add(link)
                    result['results'].append(dict(url=link, title=title, excerpt=excerpt))
                    if len(result['results']) == 6:
                        break
            result.update(status='available' if result['results'] else 'no_result',
                          notice=f'已取得{len(result["results"])}条景点搜索摘录，地点仍须同城核验')
        except (httpx.HTTPError, ValueError, TypeError, AttributeError, ET.ParseError):
            pass
        return result

