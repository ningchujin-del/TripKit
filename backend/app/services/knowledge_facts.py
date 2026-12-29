"""Canonical scenic facts frozen with each indexed revision, not model output."""
import json
from app.services.knowledge_text import clean_text


def attraction_facts(attraction, destination):
    return dict(attraction_id=attraction.id, city=destination.city, name=attraction.name,
        address=attraction.address or '', description=clean_text(attraction.description or ''),
        opening_hours=clean_text(attraction.opening_hours or ''), contact_phone=attraction.contact_phone or '',
        ticket_price=float(attraction.ticket_price) if attraction.ticket_price is not None else None,
        longitude=attraction.longitude, latitude=attraction.latitude,
        coordinate_system=attraction.coordinate_system or 'GCJ02',
        category=attraction.category or '其他', level=attraction.level or '')


def facts_content(facts):
    return clean_text('\n'.join([
        f'城市：{facts["city"]}', f'景点：{facts["name"]}', f'地址：{facts["address"] or "未提供"}',
        f'简介：{facts["description"] or "未提供"}', f'开放时间：{facts["opening_hours"] or "未提供"}',
        f'联系电话：{facts["contact_phone"] or "未提供"}',
        f'参考门票：{str(facts["ticket_price"])+"元" if facts["ticket_price"] is not None else "未提供"}',
        '结构化景点事实：'+json.dumps(facts, ensure_ascii=False, sort_keys=True, separators=(',', ':')),
    ]))


def import_provenance(source, name, address=''):
    text = source.content
    offset = next((position for value in (name, address) if value and (position := text.find(value)) >= 0), -1)
    return dict(kind='document_import', document_id=source.id, document_revision=source.revision,
        document_title=source.title, filename=source.filename, document_hash=source.content_hash,
        excerpt=text[max(0, offset-100):offset+1500] if offset >= 0 else '')
