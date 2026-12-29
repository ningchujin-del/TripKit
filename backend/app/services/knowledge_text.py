import io
import re
import unicodedata
import zipfile
from pathlib import Path

MAX_UPLOAD = 10 * 1024 * 1024
MAX_TEXT = 200_000


def clean_text(value):
    value = unicodedata.normalize('NFKC', value).replace('\x00', '')
    value = re.sub(r'<[^>]{1,500}>', ' ', value)
    value = ''.join(x for x in value if x in '\n\t' or not unicodedata.category(x).startswith('C'))
    value = re.sub(r'[ \t]+', ' ', value)
    value = re.sub(r' *\n *', '\n', value)
    return re.sub(r'\n{3,}', '\n\n', value).strip()


def chunks(value, size=700, overlap=100):
    result, start = [], 0
    while start < len(value):
        end = min(start + size, len(value))
        if end < len(value):
            boundary = max(value.rfind('\n', start + size//2, end), value.rfind('。', start + size//2, end))
            if boundary >= 0:
                end = boundary + 1
        part = value[start:end].strip()
        if part:
            result.append(part)
        if end >= len(value):
            break
        start = max(start + 1, end - overlap)
    return result


def parse_document(filename, data, *, allow_empty=False):
    if not data or len(data) > MAX_UPLOAD:
        raise ValueError('文件不能为空，且不能超过 10 MB')
    suffix = Path(filename).suffix.lower()
    try:
        if suffix in ('.txt', '.md'):
            try:
                value = data.decode('utf-8-sig')
            except UnicodeDecodeError:
                value = data.decode('gb18030')
        elif suffix == '.pdf':
            from pypdf import PdfReader
            reader = PdfReader(io.BytesIO(data))
            if reader.is_encrypted or len(reader.pages) > 200:
                raise ValueError('PDF 不能加密，且不能超过 200 页')
            parts, count = [], 0
            for number, page in enumerate(reader.pages, 1):
                part = page.extract_text() or ''
                count += len(part)
                if count > MAX_TEXT:
                    raise ValueError('解析后的资料不能超过 20 万字，请分批上传')
                lines = part.splitlines()
                lines = [line for index, line in enumerate(lines)
                         if not (line.strip() == str(number) and (index < 5 or index >= len(lines)-5))]
                parts.append(lines)
            # Remove repeated running headers/footers while retaining one copy
            # (including an original publication date) as source evidence.
            from collections import Counter
            repeats = Counter(line.strip() for lines in parts for line in [x for x in lines if x.strip()][:2]
                              if len(line.strip()) >= 15)
            seen, cleaned = set(), []
            for lines in parts:
                for line in lines:
                    key = line.strip()
                    if repeats[key] >= 3 and key in seen:
                        continue
                    seen.add(key)
                    cleaned.append(line)
                cleaned.append('')
            value = '\n'.join(cleaned)
        elif suffix == '.docx':
            from docx import Document
            with zipfile.ZipFile(io.BytesIO(data)) as archive:
                if len(archive.infolist()) > 1000 or sum(i.file_size for i in archive.infolist()) > 50 * 1024 * 1024:
                    raise ValueError('Word 文档解压后过大，请拆分文档')
            doc = Document(io.BytesIO(data))
            value = '\n'.join([p.text for p in doc.paragraphs] + [' | '.join(c.text for c in r.cells) for t in doc.tables for r in t.rows])
        else:
            raise ValueError('支持 TXT、Markdown、PDF 和 DOCX 文件')
    except ValueError:
        raise
    except Exception:
        raise ValueError('文档解析失败，请检查格式；扫描版 PDF 请先进行 OCR') from None
    value = clean_text(value)
    if not value and not allow_empty:
        raise ValueError('未解析到正文；扫描版 PDF 请先进行 OCR')
    if len(value) > MAX_TEXT:
        raise ValueError('解析后的资料不能超过 20 万字，请分批上传')
    return value
