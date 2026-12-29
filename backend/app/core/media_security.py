"""Decode and re-encode uploaded bitmaps; magic bytes alone are not validation."""
import base64
import io
import warnings
from PIL import Image, ImageOps


def bitmap_data_url(value, max_bytes):
    try:
        header, content = value.split(',', 1)
        expected = {'data:image/png;base64': 'PNG', 'data:image/jpeg;base64': 'JPEG',
                    'data:image/webp;base64': 'WEBP'}.get(header)
        if not expected:
            raise ValueError()
        raw = base64.b64decode(content, validate=True)
        if not raw or len(raw) > max_bytes:
            raise ValueError()
        with warnings.catch_warnings():
            warnings.simplefilter('error', Image.DecompressionBombWarning)
            # formats= avoids invoking unrelated Pillow plugins (e.g. EPS interpreters).
            with Image.open(io.BytesIO(raw), formats=['PNG', 'JPEG', 'WEBP']) as original:
                if original.format != expected or original.width * original.height > 16_000_000:
                    raise ValueError()
                image = ImageOps.exif_transpose(original)
                image.thumbnail((1280, 1280))
                image = image.convert('RGBA')
                rgb = Image.new('RGB', image.size, 'white')
                rgb.paste(image, mask=image.getchannel('A'))
                output = io.BytesIO()
                rgb.save(output, format='JPEG', quality=88)
                cleaned = output.getvalue()
                if len(cleaned) > max_bytes:
                    raise ValueError()
        return 'data:image/jpeg;base64,'+base64.b64encode(cleaned).decode('ascii')
    except Exception:
        raise ValueError('请上传有效的 PNG、JPEG 或 WebP 图片，且不超过规定大小和 1600 万像素') from None
