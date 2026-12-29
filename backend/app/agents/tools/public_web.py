"""受限读取公开网页和图片，遵循 robots 规则并固定已验证的公共地址。"""
import asyncio
import ipaddress
import socket
from html.parser import HTMLParser
from urllib.parse import urljoin, urlsplit, urlunsplit
from urllib.robotparser import RobotFileParser
import httpx
from .video_metadata import public_url


class PageText(HTMLParser):
    def __init__(self):
        super().__init__(); self.parts=[]; self.images=[]; self.skip=0
    def handle_starttag(self, tag, attrs):
        if tag in ('script','style','nav','footer','noscript'):self.skip+=1
        values=dict(attrs)
        if tag=='meta' and values.get('property') in ('og:image','og:image:url'):
            self.images.append(values.get('content',''))
    def handle_endtag(self, tag):
        if tag in ('script','style','nav','footer','noscript') and self.skip:self.skip-=1
    def handle_data(self, value):
        if not self.skip and value.strip():self.parts.append(value.strip())


class PublicWebReader:
    def __init__(self):self.robots={}

    async def read(self, url, *, limit=1_000_000, accept='text/html', robots=True):
        url=public_url(url)
        if not url:raise ValueError('仅允许公开 HTTPS 来源')
        origin=urlunsplit((*urlsplit(url)[:2],'','',''))
        if robots:
            if origin not in self.robots:
                try:
                    status,_,body,_=await self._get(origin+'/robots.txt',100_000,'text/plain')
                    if status==404:self.robots[origin]=True
                    elif status==200:
                        rule=RobotFileParser();rule.parse(body.decode('utf-8',errors='replace').splitlines());self.robots[origin]=rule
                    else:self.robots[origin]=False
                except (ValueError,httpx.HTTPError,OSError,TimeoutError):self.robots[origin]=False
            rule=self.robots[origin]
            if rule is False or rule is not True and not rule.can_fetch('TripKit',url):
                raise ValueError('来源不允许本次自动读取')
        status,mime,body,final=await self._get(url,limit,accept)
        if status!=200 or not mime.startswith(accept.split('/')[0]+'/'):
            raise ValueError('来源未返回可读取的数据')
        return dict(url=final,mime=mime,body=body)

    async def _get(self, url, limit, accept):
        for _ in range(3):
            if not public_url(url):raise ValueError('重定向来源无效')
            parsed=urlsplit(url);host=parsed.hostname.encode('idna').decode('ascii')
            async with asyncio.timeout(4):
                addresses=await asyncio.get_running_loop().getaddrinfo(host,443,type=socket.SOCK_STREAM)
            ips=list(dict.fromkeys(row[4][0] for row in addresses))
            if not ips or any(not ipaddress.ip_address(ip).is_global for ip in ips):
                raise ValueError('来源解析到非公开网络')
            # 连接使用已核验的 IP，同时保留 TLS 主机名校验，避免再次解析域名后被导向私有地址。
            ip=ips[0];authority=f'[{ip}]' if ':' in ip else ip
            target=urlunsplit(parsed._replace(netloc=authority))
            async with httpx.AsyncClient(timeout=10,follow_redirects=False,trust_env=False) as client:
                async with client.stream('GET',target,headers={'Host':host,'User-Agent':'TripKit/1.0 tourism research','Accept':accept},extensions={'sni_hostname':host}) as response:
                    if response.status_code in (301,302,303,307,308):
                        next_url=urljoin(url,response.headers.get('location',''))
                        # 重定向后通过公开读取入口复核目标页面的 robots 规则。
                        if urlsplit(next_url).hostname!=host:
                            raise ValueError('跨域跳转需使用搜索结果中的最终来源')
                        rule=self.robots.get(urlunsplit((parsed.scheme,parsed.netloc,'','','')))
                        if rule is False or rule not in (None,True) and not rule.can_fetch('TripKit',next_url):
                            raise ValueError('跳转后的页面不允许自动读取')
                        url=next_url;continue
                    value=bytearray()
                    async for part in response.aiter_bytes():
                        value.extend(part)
                        if len(value)>limit:raise ValueError('来源内容超过读取上限')
                    return response.status_code,response.headers.get('content-type','').split(';')[0],bytes(value),url
        raise ValueError('来源重定向过多')

    async def page(self, url):
        result=await self.read(url)
        parser=PageText();parser.feed(result['body'].decode('utf-8',errors='replace'))
        return dict(url=result['url'],text='\n'.join(parser.parts)[:24000],
                    images=[link for raw in parser.images[:4] if (link:=public_url(urljoin(result['url'],raw)))])

    async def image(self,url):
        from app.services.knowledge_media import normalized_image
        result=await self.read(url,limit=6_000_000,accept='image/',robots=False)
        asset=await asyncio.to_thread(normalized_image,result['body'])
        if not asset or asset.width<200 or asset.height<120:raise ValueError('来源图片不适合作为景点封面')
        return asset
