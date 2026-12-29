"""Extract actual document images, with page/paragraph evidence rather than invented captions."""
from dataclasses import dataclass, field
import hashlib
import io
from pathlib import Path
import warnings
from PIL import Image, ImageOps
from app.models.knowledge import KnowledgeImage
from app.services.knowledge_text import clean_text, parse_document

Image.MAX_IMAGE_PIXELS = 16_000_000
MAX_IMAGES = 100
MAX_IMAGE_BYTES = 20 * 1024 * 1024


@dataclass
class DocumentImage:
    data: bytes
    width: int
    height: int
    digest: str
    context: str = ''
    page: int | None = None
    mime: str = 'image/jpeg'


@dataclass
class ParsedDocument:
    content: str
    images: list[DocumentImage] = field(default_factory=list)


def normalized_image(data):
    with warnings.catch_warnings():
        warnings.simplefilter('error', Image.DecompressionBombWarning)
        with Image.open(io.BytesIO(data), formats=['JPEG','PNG','WEBP','BMP','TIFF','JPEG2000']) as original:
            if original.width * original.height > 16_000_000:
                raise ValueError('文档中单张图片不能超过 1600 万像素，请压缩后重试')
            if min(original.size) < 48:
                return None  # Running icons/bullets are not useful tourism evidence.
            image = ImageOps.exif_transpose(original)
            image.thumbnail((1280, 1280))
            if image.mode in ('RGBA', 'LA') or 'transparency' in image.info:
                rgba = image.convert('RGBA')
                rgb = Image.new('RGB', image.size, 'white')
                rgb.paste(rgba, mask=rgba.getchannel('A'))
                image = rgb
            else:
                image = image.convert('RGB')
            out = io.BytesIO()
            image.save(out, 'JPEG', quality=88)
            value = out.getvalue()
            return DocumentImage(data=value, width=image.width, height=image.height,
                digest=hashlib.sha256(value).hexdigest())


def parse_document_with_images(filename, data):
    value = parse_document(filename, data, allow_empty=True)
    result = ParsedDocument(value)
    seen, total = set(), 0

    def append(raw, context, page=None):
        nonlocal total
        asset = normalized_image(raw)
        if not asset or asset.digest in seen:
            return
        total += len(asset.data)
        if len(result.images) >= MAX_IMAGES or total > MAX_IMAGE_BYTES:
            raise ValueError('文档图片过多，请拆分上传（最多 100 张、压缩后合计 20 MB）')
        asset.context, asset.page = clean_text(context)[:2400], page
        result.images.append(asset)
        seen.add(asset.digest)

    try:
        suffix = Path(filename).suffix.lower()
        if suffix == '.pdf':
            from pypdf import PdfReader
            reader = PdfReader(io.BytesIO(data))
            for number, page in enumerate(reader.pages, 1):
                context = page.extract_text() or ''
                for item in page.images:
                    append(item.data, context, number)
        elif suffix == '.docx':
            from docx import Document
            from docx.oxml.ns import qn
            doc = Document(io.BytesIO(data))
            paragraphs = list(doc.element.body.xpath('.//w:p'))
            texts = [''.join(p.xpath('.//w:t/text()')) for p in paragraphs]
            for i, paragraph in enumerate(paragraphs):
                context = '\n'.join(texts[max(0, i-2):i+3])
                for blip in paragraph.xpath('.//a:blip'):
                    relation = blip.get(qn('r:embed'))
                    if relation and relation in doc.part.related_parts:
                        append(doc.part.related_parts[relation].blob, context)
    except ValueError:
        raise
    except Exception:
        raise ValueError('文档图片解析失败，请检查图片格式、分辨率或重新导出文档') from None
    if not result.content and not result.images:
        raise ValueError('文档未解析到文字或可用图片')
    return result


def store_images(db, source, images):
    db.flush()
    for ordinal, image in enumerate(images):
        db.add(KnowledgeImage(source_id=source.id, ordinal=ordinal, page=image.page,
            context=image.context, data=image.data, mime=image.mime, digest=image.digest,
            width=image.width, height=image.height, revision=source.revision))


def image_json(row):
    return dict(id=row.id, ordinal=row.ordinal, page=row.page, context=row.context,
        width=row.width, height=row.height, status=row.status, error=row.error,
        url=f'/api/admin/knowledge/{row.source_id}/images/{row.id}')
