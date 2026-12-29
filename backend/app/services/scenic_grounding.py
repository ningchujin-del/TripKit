"""Fail-closed scenic evidence: retrieval authorizes identities, not LLM claims."""
from sqlalchemy import select
from app.agents.provider import AgentError
from app.models.attraction import Attraction
from app.models.destination import Destination
from app.models.knowledge import KnowledgeSource, KnowledgeChunk
from app.services.knowledge_facts import attraction_facts, facts_content
from app.services.knowledge_service import fingerprint


def _place_key(value):
    import re
    return re.sub(r'[\s·（）()\-—_]', '', str(value or '')).casefold()


def current_scenic_memory(db, city, profile, snapshots):
    """景点快照只有在当前来源和向量块版本均匹配时才能用于新运行。"""
    ids = [row['chunk_id'] for row in snapshots if type(row.get('chunk_id')) is int]
    if not ids:
        return []
    chunks = db.execute(select(KnowledgeChunk.id, KnowledgeChunk.ordinal, KnowledgeSource.id,
        KnowledgeSource.attraction_id, KnowledgeSource.revision, KnowledgeSource.content_hash)
        .join(KnowledgeSource, KnowledgeChunk.source_id == KnowledgeSource.id)
        .where(KnowledgeChunk.id.in_(ids), KnowledgeSource.region == city, KnowledgeSource.kind == 'attraction',
            KnowledgeSource.active.is_(True), KnowledgeSource.status == 'ready',
            KnowledgeSource.embedding_profile == profile, KnowledgeChunk.embedding_profile == profile,
            KnowledgeChunk.revision == KnowledgeSource.revision))
    current = set(map(tuple, chunks))
    return [row for row in snapshots if row.get('embedding_profile') == profile and
            tuple(row.get(key) for key in ('chunk_id', 'chunk', 'source_id', 'attraction_id', 'revision', 'content_hash')) in current]


def grounded_catalog(catalog, knowledge, city):
    if not catalog:
        raise AgentError('未取得该城市可引用的本地或实时景点资料，请稍后重试或补充准确景点名称')
    if not knowledge or knowledge.get('storage') not in ('pgvector', 'mixed', 'live_tools'):
        raise AgentError('景点知识检索不可用，未生成攻略；请完成向量入库后重试')
    current = {row['attraction_id']: row for row in catalog}
    grounded = {}
    # 本地向量证据先建立权威同名景点集合；外部补采只补缺项，
    # 不得以同名实时摘录覆盖本地维护记录。
    sources = sorted(knowledge.get('sources', []),
        key=lambda evidence: evidence.get('kind') == 'tool_attraction')
    local_names = set()
    for evidence in sources:
        ident, facts = evidence.get('attraction_id'), evidence.get('facts') or {}
        original = current.get(ident)
        if evidence.get('kind') == 'tool_attraction':
            from app.services.tool_scenic_evidence import valid_runtime_evidence, catalog_from_evidence, scenic_evidence_current
            if original and valid_runtime_evidence(original, evidence, city) and scenic_evidence_current(evidence):
                external = catalog_from_evidence(evidence)
                if _place_key(external.get('name')) not in local_names:
                    grounded[ident] = external
            continue
        if (not original or evidence.get('channel') != 'text' or evidence.get('kind') != 'attraction'
                or evidence.get('region') != city or facts.get('city') != city or facts.get('attraction_id') != ident
                or not evidence.get('chunk_id') or not evidence.get('embedding_profile')
                or evidence.get('citation') != f'K{evidence.get("source_id")}-{evidence.get("chunk")}-v{evidence.get("revision")}'
                or not original.get('facts_fingerprint')
                or evidence.get('content_hash') != original['facts_fingerprint']
                or fingerprint(facts_content(facts)) != original['facts_fingerprint']):
            continue
        row = grounded.setdefault(ident, dict(id=f'db-{ident}', attraction_id=ident,
            name=facts['name'], address=facts['address'], description=facts['description'], category=facts.get('category'),
            opening_hours=facts['opening_hours'], contact_phone=facts['contact_phone'],
            ticket_cny=facts['ticket_price'] if facts['ticket_price'] is not None else 0.,
            ticket_price_known=facts['ticket_price'] is not None,
            indoor=facts.get('indoor') if type(facts.get('indoor')) is bool else None,
            indoor_known=type(facts.get('indoor')) is bool,
            longitude=facts['longitude'], latitude=facts['latitude'], coordinate_system=facts['coordinate_system'],
            area=city, citation_ids=[], facts_fingerprint=original['facts_fingerprint'], catalog_source='pgvector'))
        row['image_url'] = original.get('image_url', '')
        if row['image_url'] and row.get('catalog_source') == 'pgvector':
            row.update(image_kind='admin_cover',
                image_source=original.get('image_source') or '/api/admin/attractions')
        row['citation_ids'].append(evidence['citation'])
        local_names.add(_place_key(row['name']))
    if not grounded:
        raise AgentError('未取得本市有效的本地检索证据或实时工具证据，未生成无来源的景点')
    return list(grounded.values())


def validate_grounded_plan(db, plan, profile, *, scenic_ttl_seconds=None):
    """Recheck evidence immediately before the atomic guide/result commit.

    Updates, deletion, disabling and index/profile changes during generation
    cannot silently publish stale facts. Lock current POIs before their sources.
    """
    evidence = {row['citation']: row for row in plan.get('knowledgeSources', [])}
    stops = [stop for day in plan['days'] for stop in day['stops']]
    ids = sorted({s['attractionId'] for s in stops if type(s.get('attractionId')) is int})
    current = {a.id: (a, d) for a, d in db.execute(select(Attraction, Destination).join(Destination)
        .where(Attraction.id.in_(ids)).order_by(Attraction.id).with_for_update(of=Attraction))}
    local_hits = [evidence[citation] for stop in stops if type(stop.get('attractionId')) is int
                  for citation in stop.get('citation_ids', []) if citation in evidence]
    source_ids = {hit.get('source_id') for hit in local_hits if type(hit.get('source_id')) is int}
    chunk_ids = {hit.get('chunk_id') for hit in local_hits if type(hit.get('chunk_id')) is int}
    sources = {row.id: row for row in db.scalars(select(KnowledgeSource)
        .where(KnowledgeSource.id.in_(source_ids)).order_by(KnowledgeSource.id).with_for_update())} if source_ids else {}
    chunks = {row.id: row for row in db.scalars(select(KnowledgeChunk)
        .where(KnowledgeChunk.id.in_(chunk_ids)))} if chunk_ids else {}
    for stop in stops:
        if stop.get('photo'):
            from app.services.scenic_photos import validate_photo
            validate_photo(db, stop, plan['requirements']['destination'])
        if str(stop.get('attractionId', '')).startswith('ext-'):
            from app.services.tool_scenic_evidence import validate_tool_stop
            validate_tool_stop(db, stop, plan['requirements']['destination'], plan.get('knowledgeSources', []),
                               fresh=True, ttl_seconds=scenic_ttl_seconds)
            continue
        references = stop.get('citation_ids', [])
        if not references or stop['attractionId'] not in current:
            raise AgentError('景点缺少有效知识来源，未保存攻略')
        a, d = current[stop['attractionId']]
        facts = attraction_facts(a, d)
        digest = fingerprint(facts_content(facts))
        for citation in references:
            hit = evidence.get(citation)
            if not hit or hit.get('channel') != 'text' or hit.get('attraction_id') != a.id:
                raise AgentError('景点引用与检索证据不匹配，未保存攻略')
            source = sources.get(hit.get('source_id'))
            chunk = chunks.get(hit.get('chunk_id'))
            if (not source or not chunk or not source.active or source.status != 'ready'
                    or source.region != d.city or source.attraction_id != a.id
                    or source.revision != hit['revision'] or chunk.revision != source.revision
                    or chunk.source_id != source.id or chunk.ordinal != hit['chunk']
                    or source.embedding_profile != profile or chunk.embedding_profile != profile
                    or source.content_hash != digest or chunk.facts != facts
                    or citation != f'K{source.id}-{chunk.ordinal}-v{source.revision}'):
                raise AgentError('生成期间景点资料或索引已变化，未保存旧版攻略，请重新生成')
        expected = {'name': facts['name'], 'address': facts['address'],
            'description': facts['description'] or '暂无景点简介',
            'opening_hours': facts['opening_hours'],
            'cost': facts['ticket_price'] if facts['ticket_price'] is not None else 0.}
        for field, value in expected.items():
            actual = stop.get(field, '') if field == 'opening_hours' else stop.get(field)
            if actual != value:
                raise AgentError(f'景点「{facts["name"]}」的{field}与本地向量证据不一致，未保存攻略')
    return plan
