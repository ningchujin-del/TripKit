"""查找可以追溯来源且匹配兴趣点的真实照片。"""
import json
import re
from html.parser import HTMLParser
import httpx
from urllib.parse import urlsplit, urlunsplit
from .video_metadata import public_url
from .web_search import bing_get
from .douyin_mcp import normalize_name


def matches_place(caption, city, name):
    text = normalize_name(caption)
    city_key = normalize_name(city)
    name_key = normalize_name(name)
    compact_name = re.split(r'[（(]', name, maxsplit=1)[0]
    aliases = {name_key, normalize_name(compact_name)}
    aliases.update(alias.removeprefix(city_key) for alias in tuple(aliases))
    return city_key in text and any(len(alias) >= 3 and alias in text for alias in aliases)


def poi_image_url(value):
    # 高德可能为支持 HTTPS 的图片主机返回 HTTP 链接。
    # 仅对已确认的主机升级协议。
    if isinstance(value,str):
        try:
            parsed=urlsplit(value)
            if parsed.scheme=='http' and parsed.hostname in ('store.is.autonavi.com','aos-cdn-image.amap.com') and not parsed.username and not parsed.password:
                value=urlunsplit(parsed._replace(scheme='https'))
        except ValueError:
            return ''
    return public_url(value)


class ScenicPhotoSearch:
    def __init__(self, config, transport=None):
        self.config, self.transport = config, transport

    async def poi_photo(self, city, name, poi_id):
        """只有编号、城市和名称均匹配时，才采用该兴趣点的真实照片。"""
        from .mcp_gateway import secret
        key=secret(self.config.amap_maps_api_key) or secret(self.config.amap_metro_mcp_api_key)
        if not key or not poi_id:
            return None
        normalize=lambda text:re.sub(r'[\s·（）()\-]','',str(text or '')).replace(city.removesuffix('市'),'')
        try:
            async with httpx.AsyncClient(timeout=7,follow_redirects=False,transport=self.transport) as client:
                response=await client.get('https://restapi.amap.com/v3/place/detail',params={'key':key,'id':poi_id,'extensions':'all'})
                response.raise_for_status()
            body=response.json()
            if str(body.get('status'))!='1':
                return None
            for poi in body.get('pois',[])[:3]:
                if poi.get('id')!=poi_id or normalize(poi.get('name'))!=normalize(name) or str(poi.get('cityname') or '').removesuffix('市')!=city.removesuffix('市'):
                    continue
                for photo in poi.get('photos',[])[:6]:
                    url=poi_image_url(photo.get('url')) if isinstance(photo,dict) else ''
                    if url:
                        from urllib.parse import urlencode
                        source='https://uri.amap.com/marker?'+urlencode({'position':poi.get('location',''),'name':poi['name']})
                        return dict(url=url,source_url=source,caption=poi['name']+'地点资料图片',kind='source_photo',provider='地点图片资料')
        except (httpx.HTTPError,ValueError,TypeError,AttributeError):
            pass
        return None

    async def search(self, city, name):
        rows = await self.candidates(city, name)
        return rows[0] if rows else None

    async def candidates(self, city, name, *, category=''):
        if self.config.web_search_provider == 'tavily':
            results = await self.tavily_candidates(city, name)
            if results:
                return results
        normalize = lambda value: re.sub(r'[\s·（）()\-：:，,]', '', str(value or ''))
        def matches(caption):
            text = normalize(caption)
            if category:
                words = {'scenic': ('景区', '景点', '风景', '公园'),
                         'hotel': ('酒店', '宾馆', '住宿'), 'food': ('美食', '小吃', '菜', '餐')}
                return normalize(city.removesuffix('市')) in text and any(word in text for word in words[category])
            return normalize(name) in text and normalize(city.removesuffix('市')) in text
        class Images(HTMLParser):
            def __init__(self):
                super().__init__(); self.rows=[]
            def handle_starttag(self, tag, attrs):
                raw=dict(attrs).get('m')
                if tag!='a' or not raw:
                    return
                try:
                    item=json.loads(raw)
                    image,source=public_url(item.get('murl')),public_url(item.get('purl'))
                    caption=str(item.get('t') or item.get('desc') or '')
                    if image and source and matches(caption):
                        self.rows.append(dict(url=image,source_url=source,caption=caption[:400],kind='search_photo',provider='Bing Images'))
                except (ValueError,TypeError,AttributeError):
                    pass
        try:
            async with httpx.AsyncClient(timeout=7,follow_redirects=False,transport=self.transport) as client:
                topic = {'scenic': '景点', 'hotel': '酒店', 'food': '美食'}.get(category)
                query = city+topic if topic else name if city.removesuffix('市') in name else city+name
                response=await bing_get(client,'/images/search',{'q':query})
                response.raise_for_status()
            if len(response.content)>3_000_000:
                return []
            parser=Images();parser.feed(response.text)
            return parser.rows[:6]
        except (httpx.HTTPError,ValueError):
            return []

    async def tavily_candidates(self, city, name):
        key=self.config.web_search_api_key.get_secret_value()
        if self.config.web_search_provider != 'tavily' or not key:
            return []
        try:
            async with httpx.AsyncClient(timeout=8,follow_redirects=False,transport=self.transport) as client:
                response=await client.post('https://api.tavily.com/search',headers={'Authorization':'Bearer '+key},
                    json={'query':f'{city}{name.removeprefix(city)}图片','include_images':True,
                          'include_image_descriptions':True,'include_answer':False,'max_results':3})
                response.raise_for_status()
            body=response.json()
            if not isinstance(body,dict):
                return []
            matches = []
            seen = set()
            for image in body.get('images',[])[:12]:
                if not isinstance(image,dict):
                    continue
                description = str(image.get('description') or '')
                title = str(image.get('title') or '')
                caption = f'{title} {description}'.strip()
                url=public_url(image.get('url'))
                if (url and url not in seen and not re.search(r'\b(?:thumbnail|logo|icon|sprite)\b|缩略图|示意图',
                        urlsplit(url).path+' '+caption, re.I) and matches_place(caption, city, name)):
                    seen.add(url)
                    matches.append(dict(url=url,source_url=public_url(image.get('source_url')) or url,
                        caption=caption[:400],kind='tavily_photo',provider='Tavily Images'))
            return matches[:3]
        except (httpx.HTTPError,TypeError,ValueError):
            return []
