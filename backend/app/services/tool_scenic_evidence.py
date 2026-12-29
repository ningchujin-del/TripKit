"""Server-created tool evidence, rechecked against an immutable database snapshot."""
from datetime import UTC, datetime
from uuid import uuid4
import json
from app.models.scenic_evidence import ToolScenicEvidence
from app.services.knowledge_service import fingerprint
from app.agents.services.observations import evidence_is_current
from app.core.agent_policy import execution_policy

PROVIDER_SOURCES = {'douyin': 'douyin_mcp', 'amap': 'amap_mcp', 'web_search': 'web_search'}


def digest(facts):
    return fingerprint(json.dumps(facts, ensure_ascii=False, sort_keys=True, separators=(',', ':')))


def catalog_from_evidence(evidence):
    facts = evidence['facts']
    return dict(id=facts['attraction_id'], attraction_id=facts['attraction_id'],
        name=facts['name'], address=facts['address'], description=facts['description'],
        opening_hours='', contact_phone='', ticket_cny=0., ticket_price_known=False,
        longitude=facts['longitude'], latitude=facts['latitude'], coordinate_system='GCJ02',
        location=[facts['longitude'], facts['latitude']], location_source='amap_mcp', _verified_city=facts['city'],
        poi_id=facts['poi_id'], area=facts['city'], category='其他',
        image_url=facts.get('image_url', ''), image_source=facts['source_url'],
        image_kind=facts.get('image_kind', 'source_photo'), video_description=facts.get('video_description', ''),
        source_url=facts['source_url'], facts_fingerprint=evidence['content_hash'],
        citation_ids=[evidence['citation']], catalog_source=PROVIDER_SOURCES[evidence.get('provider', 'douyin')])


def persist_places(db, city, places):
    records = []
    for place in places:
        provider = place.get('provider', 'douyin')
        if provider not in PROVIDER_SOURCES:
            raise ValueError('不支持的景点证据来源')
        ident = 'ext-'+uuid4().hex
        facts = dict(attraction_id=ident, city=city, name=place['name'], address=place['address'],
            description=place['description'], longitude=place['longitude'], latitude=place['latitude'],
            poi_id=place['poi_id'], source_url=place['source_url'], image_url=place['image_url'],
            image_kind=place.get('image_kind', 'source_photo'), video_description=place.get('video_description', '')[:6000],
            video_id=place.get('video_id', ''))
        evidence = dict(citation='E'+ident[4:], source_id=ident, attraction_id=ident,
            title=place['name'], region=city, channel='text', kind='tool_attraction',
            provider=provider, facts=facts, content_hash=digest(facts),
            fetched_at=place['fetched_at'], verified_at=datetime.now(UTC).isoformat(),
            tool=place['tool'], url=place['source_url'], revision=1, text=place['description'],
            provenance=dict(kind='live_tool', description='内容为原始来源摘录；位置已同城核验，票价与开放时间未知'))
        db.add(ToolScenicEvidence(id=ident, city=city, facts=facts, evidence=evidence))
        records.append(evidence)
    db.flush()
    return records


def valid_runtime_evidence(row, evidence, city):
    facts = evidence.get('facts') or {}
    return (evidence.get('kind') == 'tool_attraction' and evidence.get('provider') in PROVIDER_SOURCES
        and evidence.get('region') == facts.get('city') == city
        and evidence.get('citation') == 'E'+str(facts.get('attraction_id', ''))[4:]
        and evidence.get('content_hash') == digest(facts)
        and row.get('facts_fingerprint') == evidence.get('content_hash')
        and row.get('attraction_id') == facts.get('attraction_id'))


def validate_tool_stop(db, stop, city, sources, *, fresh=False, ttl_seconds=None):
    from app.agents.provider import AgentError
    ident = stop.get('attractionId')
    record = db.get(ToolScenicEvidence, ident) if isinstance(ident, str) else None
    if not record or record.city != city:
        raise AgentError('实时景点缺少服务端保存的来源快照')
    refs = stop.get('citation_ids') or []
    expected = record.evidence
    if expected.get('provider') not in PROVIDER_SOURCES or not valid_runtime_evidence(
            {'attraction_id': ident, 'facts_fingerprint': expected.get('content_hash')}, expected, city):
        raise AgentError('实时景点来源类型或证据摘要无效')
    if refs != [expected['citation']] or next((s for s in sources if s.get('citation') == refs[0]), None) != expected:
        # Final rendering adds a harmless cited flag to sources.
        supplied = next((s for s in sources if refs and s.get('citation') == refs[0]), {})
        if refs != [expected['citation']] or {k:v for k,v in supplied.items() if k != 'cited'} != expected:
            raise AgentError('实时景点引用已被修改或与来源快照不符')
    if fresh and not scenic_evidence_current(expected, ttl_seconds=ttl_seconds):
        raise AgentError('实时景点核验已超出有效期，请重新查询')
    canonical = catalog_from_evidence(expected)
    expected_image = canonical['image_url'] or '/images/planner/place-illustration.svg'
    if stop.get('photo'):
        from app.services.scenic_photos import validate_photo
        expected_image = validate_photo(db, stop, city)['url']
    if (stop.get('name') != canonical['name'] or stop.get('address') != canonical['address']
            or stop.get('description') != (canonical['description'] or '暂无景点简介')
            or stop.get('cost') != 0 or stop.get('costKnown') is not False
            or stop.get('opening_hours') or stop.get('contact_phone')
            or stop.get('image') != expected_image):
        raise AgentError('实时景点事实被改写；未知票价、开放时间不能填充')
    return canonical


def scenic_evidence_current(evidence, *, ttl_seconds=None):
    ttl = ttl_seconds or execution_policy.get().scenic_evidence_ttl_seconds
    return evidence_is_current(evidence.get('verified_at'), ttl)
