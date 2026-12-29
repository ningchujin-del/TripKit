"""归一化真实视频元数据和嵌套封面，图片链接以工具返回为准。"""
import ipaddress
import json
from urllib.parse import urlsplit

MEDIA_HOSTS = ('douyinpic.com', 'byteimg.com', 'pstatp.com', 'ibytedtos.com', 'bytecdn.cn')


def public_url(value):
    if not isinstance(value, str) or len(value) > 4000 or '[已隐藏' in value:
        return ''
    try:
        url = urlsplit(value)
        host = (url.hostname or '').lower()
        if url.scheme != 'https' or not host or url.username or url.password or url.port not in (None, 443):
            return ''
        if host in ('localhost', 'metadata.google.internal') or '.' not in host or host.endswith(('.local', '.internal', '.localhost')):
            return ''
        try:
            if not ipaddress.ip_address(host).is_global:
                return ''
        except ValueError:
            pass
        return value
    except ValueError:
        return ''


def signed_image_url(value):
    """只接受已知的公共图片 CDN，任意 URL 中的认证参数不得保留。"""
    link = public_url(value)
    host = urlsplit(link).hostname or ''
    return bool(link and any(host == domain or host.endswith('.'+domain) for domain in MEDIA_HOSTS))


def decode_video_payload(value):
    # MCP 服务可能用另一个 JSON 对象或内容块包装 JSON 字符串。
    for _ in range(3):
        if not isinstance(value, str):
            break
        try:
            value = json.loads(value)
        except (ValueError, TypeError):
            break
    return value


def extract_video_metadata(payload):
    texts, covers, ids = [], [], []
    def image_links(value, depth=0):
        if depth > 5:
            return []
        if isinstance(value, str):
            return [value] if public_url(value) else []
        if isinstance(value, list):
            return [url for item in value[:12] for url in image_links(item, depth+1)]
        if isinstance(value, dict):
            # 头像、play_addr 和 download_addr 均不参与封面提取。
            return [url for key in ('url', 'url_list', 'uri', 'image_url')
                    for url in image_links(value.get(key), depth+1)]
        return []
    def walk(value, depth=0):
        if depth > 8:
            return
        value = decode_video_payload(value)
        if isinstance(value, dict):
            if value.get('success') is False or value.get('isError') is True:
                return
            for key, child in value.items():
                if key in ('title', 'desc', 'description', 'caption', 'poi_name', 'attraction_name') and isinstance(child, str):
                    texts.append(child[:4000])
                if key in ('cover', 'origin_cover', 'dynamic_cover', 'cover_url', 'image_url', 'thumbnail', 'thumbnail_url', 'images'):
                    covers.extend(image_links(child))
                if key in ('aweme_id', 'video_id') and isinstance(child, (str,int)):
                    ids.append(str(child)[:80])
                if key not in ('author', 'music', 'avatar', 'download_url', 'play_addr', 'download_addr'):
                    if isinstance(child, (dict,list)) or key in ('data', 'result', 'text'):
                        walk(child, depth+1)
        elif isinstance(value, list):
            for child in value[:30]:
                walk(child, depth+1)
    walk(payload)
    return dict(text='\n'.join(dict.fromkeys(texts))[:6000],
        images=list(dict.fromkeys(covers))[:6], video_id=next(iter(ids), ''))


def place_excerpt(text, name, limit=500):
    """截取地点名称附近的一小段来源原文。"""
    start = text.find(name)
    return text[max(0,start-60):max(0,start-60)+limit] if start >= 0 else ''
