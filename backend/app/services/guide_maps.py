"""Persist real route geometry separately from attraction/catalog evidence."""
from copy import deepcopy
from uuid import uuid4
import re
from fastapi import HTTPException
from app.models.scenic_evidence import ToolScenicEvidence


def persist_map(db, city, stops, mode, data):
    ident = 'map-' + uuid4().hex
    snapshot = dict(data, snapshot_id=ident, mode=mode, destination=city)
    db.add(ToolScenicEvidence(id=ident, city=city, facts=snapshot,
        evidence={'kind':'route_map','mode':mode,'stops':[
            {'id':s.id,'name':s.name,'attraction_id':s.attraction_id} for s in stops]}))
    db.commit()
    return snapshot


def restore_map(db, raw, stops, city):
    if not isinstance(raw,dict) or not raw.get('snapshot_id'):
        return None  # Legacy/client-supplied geometry is not verified road data.
    if not isinstance(raw['snapshot_id'],str) or not re.fullmatch(r'map-[0-9a-f]{32}',raw['snapshot_id']):
        raise HTTPException(422,'路线地图快照编号无效')
    record = db.get(ToolScenicEvidence,raw['snapshot_id'])
    if not record or record.city != city or record.evidence.get('kind') != 'route_map':
        raise HTTPException(422,'路线地图缺少有效的服务端快照，请重新查询线路后保存')
    original = {s['id']:s for s in record.evidence['stops']}
    ids = [s.get('id') for s in stops]
    original_order = [s['id'] for s in record.evidence['stops'] if s['id'] in ids]
    if ids != original_order or any(s.get('id') not in original or
            s.get('name') != original[s['id']]['name'] or
            str(s.get('attractionId','')).removeprefix('db-') != str(original[s['id']].get('attraction_id','')).removeprefix('db-')
            for s in stops):
        # Edits invalidate the old map rather than preserving an obsolete route.
        return None
    value = deepcopy(record.facts)
    pairs = set(zip(ids,ids[1:]))
    value['points'] = [p for p in value.get('points',[]) if p['id'] in ids]
    value['routes'] = [r for r in value.get('routes',[]) if (r['from'],r['to']) in pairs]
    value['unresolved'] = [ident for ident in ids if ident not in {p['id'] for p in value['points']}]
    return value
