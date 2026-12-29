"""Small display avatars; stored uploads are never modified during reads."""
import base64
from collections import OrderedDict
import hashlib
import io
from threading import Lock
import warnings

from PIL import Image, ImageOps

_cache = OrderedDict()
_lock = Lock()


def display_avatar(raw):
    if not raw or not raw.startswith('data:') or len(raw) <= 20_000:
        return raw or ''
    key = hashlib.sha256(raw.encode()).hexdigest()
    with _lock:
        if key in _cache:
            _cache.move_to_end(key)
            return _cache[key]
    result = ''
    try:
        if len(raw) > 7_000_000:
            raise ValueError('Oversize avatar')
        data = base64.b64decode(raw.split(',', 1)[1], validate=True)
        with warnings.catch_warnings():
            warnings.simplefilter('error', Image.DecompressionBombWarning)
            with Image.open(io.BytesIO(data), formats=['PNG', 'JPEG', 'WEBP']) as original:
                if original.width * original.height > 16_000_000:
                    raise ValueError('Oversize avatar dimensions')
                image = ImageOps.exif_transpose(original)
                image.thumbnail((192, 192))
                rgba = image.convert('RGBA')
                rgb = Image.new('RGB', rgba.size, 'white')
                rgb.paste(rgba, mask=rgba.getchannel('A'))
                out = io.BytesIO()
                rgb.save(out, 'JPEG', quality=80, optimize=True)
                result = 'data:image/jpeg;base64,' + base64.b64encode(out.getvalue()).decode('ascii')
    except (ValueError, IndexError, OSError, Image.DecompressionBombWarning, Image.DecompressionBombError):
        pass  # The frontend's existing initial-letter avatar covers invalid historical uploads.
    with _lock:
        _cache[key] = result
        _cache.move_to_end(key)
        while len(_cache) > 64:
            _cache.popitem(last=False)
    return result
