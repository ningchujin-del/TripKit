"""供目的地智能体使用的统一旅游证据检索工具。"""
from typing import Protocol
from sqlalchemy import select
from app.models.destination import Destination
from app.models.knowledge import KnowledgeSource
from app.services.destination_catalog import catalog_snapshot
from app.services.scenic_grounding import grounded_catalog
from app.services.embeddings import EmbeddingProvider


class TourismSearchTools(Protocol):
    async def search_destination(self, destination: str, query: str, requirements: dict) -> dict: ...
    async def search_attractions(self, destination: str, query: str, requirements: dict) -> list[dict]: ...
    async def get_attraction_detail(self, attraction_id: str) -> dict: ...
    async def get_attraction_hours(self, attraction_id: str) -> dict: ...
    async def get_ticket_price(self, attraction_id: str) -> dict: ...
    async def get_attraction_location(self, attraction_id: str) -> dict: ...


class ProjectTourismSearchTools:
    """适配项目已授权的景点目录、pgvector 及高德 MCP。

    景点标识和事实来自当前本地向量检索的记录。高德 MCP 负责补充坐标，门票与开放时间由景点证据提供。
    """

    def __init__(self, factory, config, amap_gateway=None):
        self.factory, self.config, self.amap_gateway = factory, config, amap_gateway
        self._research: dict[tuple[str, str], dict] = {}

    async def search_destination(self, destination: str, query: str, requirements: dict) -> dict:
        with self.factory() as db:
            row = db.scalar(select(Destination).where(Destination.city == destination,
                                                      Destination.country == '中国'))
            description = row.description if row else None
            catalog = catalog_snapshot(db, destination)
        if not catalog:
            result = {'status': 'unavailable', 'destination': destination, 'description': description,
                      'catalog': [], 'knowledge': {'status': 'empty', 'storage': 'pgvector', 'sources': []},
                      'notice': '该目的地没有已授权维护的景点资料'}
            self._research[(destination, query)] = result
            return result
        from app.services.knowledge_service import retrieve
        question = ' '.join([destination, query, *requirements.get('interests', []),
                             str(requirements.get('travel_date') or ''),
                             '热门景点 小众景点 开放时间 门票 适合人群 季节推荐'])
        knowledge = await retrieve(self.factory, destination, question,
            provider=EmbeddingProvider(self.config),
            attraction_ids=[row['attraction_id'] for row in catalog], require_attractions=True)
        if knowledge.get('status') != 'ready' or knowledge.get('storage') != 'pgvector':
            result = {'status': 'unavailable', 'destination': destination, 'description': description,
                      'catalog': catalog, 'knowledge': knowledge,
                      'notice': knowledge.get('notice') or 'pgvector 景点资料不可用'}
            self._research[(destination, query)] = result
            return result
        grounded = grounded_catalog(catalog, knowledge, destination)
        source_ids = {hit['source_id'] for hit in knowledge['sources']}
        with self.factory() as db:
            updated = dict(db.execute(select(KnowledgeSource.id, KnowledgeSource.updated_at)
                                      .where(KnowledgeSource.id.in_(source_ids))).all()) if source_ids else {}
        by_attraction = {}
        for hit in knowledge['sources']:
            if hit.get('channel') == 'text':
                by_attraction.setdefault(hit['attraction_id'], []).append(hit)
        candidates = []
        for row in grounded:
            sources = by_attraction.get(row['attraction_id'], [])
            if not sources:
                continue
            hit = max(sources, key=lambda item: item.get('similarity', 0))
            facts = hit.get('facts') or {}
            candidates.append({**row, 'facts': facts, 'evidence': sources,
                               'last_updated': updated.get(hit['source_id'])})
        result = {'status': 'ready' if candidates else 'unavailable', 'destination': destination,
                  'description': description, 'catalog': catalog, 'knowledge': knowledge,
                  'candidates': candidates, 'notice': knowledge.get('notice', '')}
        self._research[(destination, query)] = result
        return result

    async def search_attractions(self, destination: str, query: str, requirements: dict) -> list[dict]:
        result = self._research.get((destination, query))
        if result is None:
            result = await self.search_destination(destination, query, requirements)
        if result.get('status') != 'ready':
            return []
        # 按数据库中的标准编号去重，保留检索得分最高的结果。
        unique = {}
        for candidate in result['candidates']:
            ident = str(candidate['attraction_id'])
            if ident not in unique or candidate['evidence'][0].get('similarity', 0) > unique[ident]['evidence'][0].get('similarity', 0):
                unique[ident] = candidate
        return list(unique.values())

    def _candidate(self, attraction_id: str):
        for result in self._research.values():
            for candidate in result.get('candidates', []):
                if str(candidate['attraction_id']) == str(attraction_id) or candidate['id'] == str(attraction_id):
                    return candidate
        return None

    async def get_attraction_detail(self, attraction_id: str) -> dict:
        row = self._candidate(attraction_id)
        if not row:
            return {'status': 'unknown', 'attraction_id': attraction_id}
        return {'status': 'verified_record', 'facts': row['facts'], 'evidence': row['evidence'],
                'last_updated': row['last_updated']}

    async def get_attraction_hours(self, attraction_id: str) -> dict:
        detail = await self.get_attraction_detail(attraction_id)
        value = detail.get('facts', {}).get('opening_hours') if detail.get('status') == 'verified_record' else None
        return {'value': value or None, 'status': 'verified_record' if value else 'unknown',
                'evidence': detail.get('evidence', [])}

    async def get_ticket_price(self, attraction_id: str) -> dict:
        detail = await self.get_attraction_detail(attraction_id)
        facts = detail.get('facts') or {}
        value = facts.get('ticket_price') if detail.get('status') == 'verified_record' else None
        return {'value': value, 'currency': 'CNY', 'status': 'verified_reference' if value is not None else 'unknown',
                'evidence': detail.get('evidence', [])}

    async def get_attraction_location(self, attraction_id: str) -> dict:
        return (await self.get_attraction_locations([attraction_id])).get(str(attraction_id), {
            'longitude': None, 'latitude': None, 'coordinate_system': None, 'source_type': 'unknown'})

    async def get_attraction_locations(self, attraction_ids: list[str]) -> dict:
        """批量查询坐标，减少 MCP 连接次数。"""
        rows = {str(ident): self._candidate(ident) for ident in attraction_ids}
        locations = {}
        missing_by_city = {}
        for ident, candidate in rows.items():
            if not candidate:
                locations[ident] = {'longitude': None, 'latitude': None, 'coordinate_system': None, 'source_type': 'unknown'}
                continue
            facts = candidate['facts']
            if facts.get('longitude') is not None and facts.get('latitude') is not None:
                locations[ident] = {'longitude': facts['longitude'], 'latitude': facts['latitude'],
                    'coordinate_system': facts.get('coordinate_system') or 'GCJ02',
                    'source_type': 'pgvector', 'evidence': candidate['evidence']}
            else:
                missing_by_city.setdefault(facts.get('city') or candidate['area'], []).append(candidate)
        if self.amap_gateway:
            from app.services.amap_service import AMapService
            for city, candidates in missing_by_city.items():
                result = await AMapService(self.amap_gateway).map_data(city, [{
                    'id': row['id'], 'name': row['name'], 'address': row['address'],
                } for row in candidates], with_routes=False)
                for point in result.get('points', []):
                    locations[str(point['id'])] = {'longitude': point['location'][0], 'latitude': point['location'][1],
                        'coordinate_system': 'GCJ-02', 'source_type': 'amap_mcp',
                        'poi_id': point.get('poi_id'), 'fetched_at': result.get('fetched_at')}
        for ident in rows:
            locations.setdefault(ident, {'longitude': None, 'latitude': None, 'coordinate_system': None, 'source_type': 'unknown'})
        return locations
