"""目的地智能体"""
import asyncio
from datetime import date
import logging
from pydantic import BaseModel, ConfigDict, Field
from app.agents.contract import Agent, AgentExecutionError, PROMPT_DIR
from app.agents.services.route_policy import city_route_policy
from app.agents.schemas.destination import (
    AttractionResearchItem, DestinationResearchResult, DestinationSelection,
    LocationInfo, SelectionRecommendation, SourceReference,
)
from app.agents.schemas.travel_requirements import RequirementExtraction
from app.agents.tools.tourism_research import TourismSearchTools
from app.agents.services.travel_react import Capability, TaskPhase, TravelSpecialist
from app.agents.services.observations import evidence_is_current

logger = logging.getLogger(__name__)


class DestinationAgent(TravelSpecialist):
    agent = 'destination'

    def research(self, *, select, retrieve, finish):
        from app.agents.nodes.knowledge_node import needs_supplement

        async def supplement(state, runtime):
            return await finish(state, runtime, supplement=True)

        def choose(state, used):
            if not used:
                if state.get('destination') and 'destination' not in state.get('repair_nodes', []):
                    return 'destination'
                return 'scenic.retrieve'
            if used == ['scenic.retrieve']:
                if getattr(self.runtime, 'supplement_knowledge', None) and needs_supplement(state, self.runtime.routing_policy):
                    return 'scenic.supplement'
                return 'scenic.verify'
            return 'destination' if 'destination' not in used else None

        def hydrate(state, memory, runtime):
            previous = memory.get('scenic_search') or {}
            if (previous.get('scope') != state['requirements'] or not evidence_is_current(
                    previous.get('captured_at'), runtime.execution_limits.scenic_evidence_ttl_seconds)):
                return {}, []
            available = {row.get('attraction_id'): row.get('facts_fingerprint') for row in state.get('catalog', [])}
            sources = [row for row in previous.get('sources', []) if row.get('content_hash')
                       and evidence_is_current(row.get('memory_observed_at'), runtime.execution_limits.scenic_evidence_ttl_seconds)
                       and row['content_hash'] == available.get(row.get('attraction_id'))]
            return ({'scenic_memory_sources': sources}, [row['citation'] for row in sources]) if sources else ({}, [])

        return self.bind('research', TaskPhase({
            'scenic.retrieve': Capability(retrieve, 'knowledge_probe', node='knowledge', writes=('retrieval_attempt',)),
            'scenic.supplement': Capability(supplement, 'knowledge', ('amap_metro', 'douyin'), node='knowledge',
                alternative=True, writes=('catalog', 'retrieval_attempt', 'pipeline_trace')),
            'scenic.verify': Capability(finish, 'knowledge', node='knowledge', writes=('catalog', 'retrieval_attempt', 'pipeline_trace')),
            'destination': Capability(select, 'destination', ('amap_metro', 'douyin')),
        }, choose, hydrate=hydrate, inputs=('task', 'requirement_analysis', 'catalog', 'knowledge', 'destination', 'itinerary'),
            memory_keys=('scenic_search',)))

    def forecast(self, handler):
        def hydrate(state, memory, runtime):
            saved = memory.get('weather') or {}
            req = state['requirements']
            if ('weather' not in state and (state.get('agent_options') or {}).get('weather') is not False
                    and saved.get('scope') == [req['destination'], req['departure'], req['days']]
                    and evidence_is_current(saved['snapshot'].get('fetched_at'), runtime.execution_limits.weather_ttl_seconds)):
                return {'weather': saved['snapshot'], 'weather_analysis': saved.get('analysis', {}),
                        'weather_memory_reused': True}, ['weather.forecast']
            return {}, []

        def choose(state, used):
            return None if used or state.get('weather_memory_reused') or (state.get('weather') and 'weather' not in state.get('repair_nodes', [])
                and self.runtime.evidence_reusable('weather', state)) else 'weather'

        return self.bind('forecast', TaskPhase({'weather': Capability(handler, 'weather', ('weather_forecast',), writes=('weather_analysis',))},
            choose, hydrate=hydrate, inputs=('weather', 'weather_analysis'), memory_keys=('weather',)))

    def risks(self, forecast, monitor, *, refresh=False):
        def choose(state, used):
            if (not used and (refresh or not self.runtime.evidence_reusable('weather', state))):
                return 'weather_refresh'
            return 'event_monitor' if 'event_monitor' not in used else None

        def hydrate(state, memory, runtime):
            requirements = state['requirements']
            notices = memory.get('notices') or {}
            snapshot = notices.get('snapshot') or {}
            ttl = 3600 * getattr(runtime.event_tool, 'max_age_hours', 24)
            if (notices.get('scope') == [requirements['destination'], requirements['departure'], requirements['days']]
                    and snapshot.get('events') and evidence_is_current(snapshot.get('checked_at'), ttl)):
                return {'event_memory_feed': snapshot}, [row['event_id'] for row in snapshot['events']]
            return {}, []

        return self.bind('risk_refresh' if refresh else 'risk_review', TaskPhase({
            'weather_refresh': Capability(forecast, 'weather', ('weather_forecast',), writes=('weather_analysis',)),
            'event_monitor': Capability(monitor, 'event_monitor', writes=('event_history', 'weather_analysis')),
        }, choose, ('itinerary',), hydrate, inputs=('destination', 'transport_plan', 'weather', 'weather_analysis', 'event_history'),
            memory_keys=('notices',)))

    def intake(self, tools):
        async def research(state, runtime):
            try:
                result = await _IntakeResearch(runtime.model, tools).execute({
                    'travel_requirements': state['travel_requirements'], 'user_input': state['user_input']})
            except AgentExecutionError as exc:
                return {'destination_info': {}, 'execution_status': 'failed',
                        'errors': [{'agent': exc.agent_name, 'message': str(exc)}]}
            return {'destination_info': result.model_dump(mode='json'), 'execution_status':
                    'destination_unavailable' if result.status == 'unavailable' else 'itinerary_planning'}

        return self.bind('intake_research', TaskPhase({
            'scenic.intake': Capability(research, 'destination_info', ('amap_metro', 'douyin'), node='destination',
                writes=('execution_status', 'errors'))},
            lambda state, used: None if used else 'scenic.intake', ('travel_requirements',), inputs=('user_input',)))


async def rank_scenic_candidates(model, city, candidates, context, *, limit):
    payload = {**context, 'candidates': candidates, 'route_policy': city_route_policy(city),
               'candidate_limit': limit}
    prompt = (PROMPT_DIR/'destination_research.txt').read_text(encoding='utf-8')
    selection = await model.structured('Destination', prompt, payload, DestinationSelection)
    result = DestinationSelection.model_validate(selection)
    allowed = {row['id'] for row in candidates}
    selected = list(dict.fromkeys(ident for ident in result.selected_attraction_ids if ident in allowed))[:limit]
    return result.model_copy(update={'selected_attraction_ids': selected,
        'recommendations': [row for row in result.recommendations if row.attraction_id in allowed]})


class DestinationAgentInput(BaseModel):
    model_config = ConfigDict(extra='forbid')
    travel_requirements: RequirementExtraction
    user_input: str = Field(default='', max_length=4000)


class _IntakeResearch(Agent[DestinationAgentInput, DestinationResearchResult]):
    name = 'Destination'
    responsibility = '使用可验证的目的地资料检索景点、筛选并提供来源标注的研究结果。'
    input_schema = DestinationAgentInput
    output_schema = DestinationResearchResult
    prompt_file = 'destination_research.txt'

    def __init__(self, llm, tools: TourismSearchTools):
        super().__init__(llm)
        self.tools = tools

    async def execute(self, payload: dict) -> DestinationResearchResult:
        try:
            request = self.input_schema.model_validate(payload)
            req = request.travel_requirements.model_dump(mode='json')
            city = request.travel_requirements.destination
            if not city:
                raise AgentExecutionError(self.name, '缺少旅游目的地，无法进行景点研究')
            query = ' '.join([
                request.user_input,
                '热门景点 小众景点 景点介绍 开放时间 门票 地理位置 游览时长 适合人群',
                *request.travel_requirements.interests,
                str(request.travel_requirements.travel_date or ''),
                request.travel_requirements.travel_style or '',
            ]).strip()
            destination_info = await self.tools.search_destination(city, query, req)
            candidates = await self.tools.search_attractions(city, query, req)
            if not candidates:
                unavailable = ['景点资料', '景点热度']
                return DestinationResearchResult(
                    destination=city, status='unavailable', attractions=[],
                    unavailable_fields=unavailable,
                    data_notice=destination_info.get('notice') or '没有已验证的 pgvector 景点资料，未使用模型记忆补充景点。',
                )

            # 模型只选择候选编号并给出明确标注为模型生成的建议，事实字段保留原始值。
            compact_candidates = [{
                'id': row['id'], 'name': row['name'], 'category': row['facts'].get('category'),
                'description': row['facts'].get('description'),
                'ticket_price': row['facts'].get('ticket_price'),
                'opening_hours': row['facts'].get('opening_hours'),
                'similarity': row['evidence'][0].get('similarity'),
            } for row in candidates]
            selection = await rank_scenic_candidates(self.llm, city, compact_candidates,
                request.model_dump(mode='json'), limit=30)
            by_id = {row['id']: row for row in candidates}
            selected_ids = list(dict.fromkeys(ident for ident in selection.selected_attraction_ids if ident in by_id))
            recommendations = {row.attraction_id: row for row in selection.recommendations
                               if row.attraction_id in by_id}
            # 供应商返回空结果或所选内容无效时，保留程序按证据生成的排序，仅接受检索结果中的候选编号。
            if not selected_ids:
                selected_ids = [row['id'] for row in self._rank(candidates, req)[:20]]
            selected = [by_id[ident] for ident in selected_ids]

            # 基于同一份证据快照并行查询详情，适配器支持时批量查询高德坐标。
            detail_rows = await asyncio.gather(*(
                self.tools.get_attraction_detail(str(row['attraction_id'])) for row in selected))
            hours_rows = await asyncio.gather(*(
                self.tools.get_attraction_hours(str(row['attraction_id'])) for row in selected))
            ticket_rows = await asyncio.gather(*(
                self.tools.get_ticket_price(str(row['attraction_id'])) for row in selected))
            location_ids = [str(row['id']) for row in selected]
            if hasattr(self.tools, 'get_attraction_locations'):
                locations = await self.tools.get_attraction_locations(location_ids)
            else:
                pairs = await asyncio.gather(*(
                    self.tools.get_attraction_location(ident) for ident in location_ids))
                locations = dict(zip(location_ids, pairs))

            pp_budget = req.get('per_person_budget')
            if pp_budget is None and req.get('total_budget') and req.get('traveler_count'):
                pp_budget = req['total_budget'] / req['traveler_count']
            month = date.fromisoformat(req['travel_date']).month if req.get('travel_date') else None
            final_items = []
            filtered_over_budget = 0
            filtered_season = 0
            for index, row in enumerate(selected):
                facts = row['facts']
                price = ticket_rows[index].get('value')
                if price is not None and pp_budget is not None and price > pp_budget:
                    filtered_over_budget += 1
                    continue
                seasons = facts.get('available_months')
                closed_months = facts.get('closed_months') or []
                if month and isinstance(seasons, list) and seasons and month not in seasons:
                    filtered_season += 1
                    continue
                if month and isinstance(closed_months, list) and month in closed_months:
                    filtered_season += 1
                    continue
                rec = recommendations.get(row['id'])
                if rec is None:
                    rec = SelectionRecommendation(attraction_id=row['id'])
                sources = self._sources(row, locations.get(row['id'], {}))
                location_data = locations.get(row['id'], {})
                location = LocationInfo.model_validate({
                    **{key: location_data.get(key) for key in
                       ('longitude', 'latitude', 'coordinate_system', 'source_type')},
                    'address': facts.get('address') or '',
                    'district': facts.get('district') or '',
                })
                interest_matches = self._interest_matches(row, req.get('interests', []))
                score = min(100., 25 + 50*max(0., min(1., float(row['evidence'][0].get('similarity') or 0)))
                            + min(25, 10*len(interest_matches)))
                duration = facts.get('recommended_duration_minutes')
                duration_origin = 'verified_record' if duration is not None else 'unknown'
                if duration is None and rec.estimated_duration_minutes:
                    duration, duration_origin = rec.estimated_duration_minutes, 'model_estimate'
                suitable = facts.get('suitable_for') or []
                suitable_origin = 'verified_record' if suitable else 'unknown'
                if not suitable and rec.estimated_suitable_for:
                    suitable, suitable_origin = rec.estimated_suitable_for, 'model_estimate'
                season_status = 'unverified'
                if month and isinstance(seasons, list) and month in seasons:
                    season_status = 'verified_suitable'
                reasons = []
                if interest_matches:
                    reasons.append('资料内容与兴趣匹配：' + '、'.join(interest_matches))
                if rec.recommendation_reason:
                    reasons.append('模型推荐建议（非景点事实）：' + rec.recommendation_reason)
                final_items.append(AttractionResearchItem(
                    attraction_id=str(row['attraction_id']),
                    attraction_name=facts.get('name') or row['name'],
                    description=facts.get('description') or None,
                    description_origin='verified_record' if facts.get('description') else 'unknown',
                    category=facts.get('category') or None,
                    indoor=facts.get('indoor'),
                    indoor_source='verified_record' if facts.get('indoor') is not None else 'unknown',
                    location=location,
                    ticket_price=price,
                    ticket_price_status=ticket_rows[index].get('status', 'unknown'),
                    opening_hours=hours_rows[index].get('value'),
                    opening_hours_status=hours_rows[index].get('status', 'unknown'),
                    recommended_duration=duration,
                    recommended_duration_origin=duration_origin,
                    suitable_for=suitable,
                    suitable_for_origin=suitable_origin,
                    popularity=facts.get('popularity'),
                    popularity_status='verified_metric' if facts.get('popularity') is not None else 'unknown',
                    recommendation_score=score,
                    recommendation_reasons=reasons,
                    seasonal_suitability=season_status,
                    source=sources,
                    last_updated=detail_rows[index].get('last_updated'),
                ))
            final_items.sort(key=lambda item: (-item.recommendation_score, item.attraction_name))
            unavailable_fields = self._unavailable_fields(final_items)
            if filtered_over_budget:
                unavailable_fields.append(f'超出人均预算的景点已过滤 {filtered_over_budget} 个')
            if filtered_season:
                unavailable_fields.append(f'与已记录季节信息不匹配的景点已过滤 {filtered_season} 个')
            status = 'ready' if final_items and not unavailable_fields else 'partial' if final_items else 'unavailable'
            notice = '开放时间和票价仅显示系统已验证记录；未提供字段标为未知。'
            if destination_info.get('notice'):
                notice += ' ' + destination_info['notice']
            if selection.rationale:
                notice += ' 推荐排序结合资料相似度与兴趣匹配；' + selection.rationale[:300]
            return DestinationResearchResult(
                destination=city, status=status, attractions=final_items,
                unavailable_fields=unavailable_fields,
                data_notice=notice,
                selected_by_agent=[item.attraction_id for item in final_items],
            )
        except AgentExecutionError:
            raise
        except Exception as exc:
            logger.warning('Destination research failed: error_type=%s', type(exc).__name__)
            raise AgentExecutionError(self.name, '目的地资料检索或筛选失败',
                code=getattr(exc, 'code', None) or type(exc).__name__,
                retry_exhausted=getattr(exc, 'retry_exhausted', False)) from exc

    @staticmethod
    def _interest_matches(candidate, interests):
        facts = candidate.get('facts', {})
        text = ' '.join(str(facts.get(key) or '') for key in ('category', 'name', 'description')).casefold()
        return [interest for interest in interests if interest and interest.casefold() in text]

    @classmethod
    def _rank(cls, candidates, requirements):
        return sorted(candidates, key=lambda row: (
            -(50*float(row['evidence'][0].get('similarity') or 0)
              + 10*len(cls._interest_matches(row, requirements.get('interests', [])))),
            row['name'],
        ))

    @staticmethod
    def _sources(candidate, location):
        sources = []
        for hit in candidate.get('evidence', []):
            sources.append(SourceReference(
                source_type='pgvector', title=hit.get('title', ''), citation=hit.get('citation', ''),
                verified_at=candidate.get('last_updated'), freshness='historical',
            ))
        if location.get('source_type') == 'amap_mcp':
            sources.append(SourceReference(source_type='amap_mcp', title='高德地图 MCP 地点详情',
                citation=str(location.get('poi_id') or ''), verified_at=location.get('fetched_at'),
                freshness='realtime'))
        return sources

    @staticmethod
    def _unavailable_fields(items):
        checks = {
            '开放时间': lambda row: row.opening_hours is not None,
            '门票价格': lambda row: row.ticket_price is not None,
            '地理位置': lambda row: row.location.longitude is not None and row.location.latitude is not None,
            '推荐游览时长': lambda row: row.recommended_duration is not None,
            '适合人群': lambda row: bool(row.suitable_for),
            '景点热度': lambda row: row.popularity is not None,
        }
        return [label for label, predicate in checks.items() if not any(predicate(item) for item in items)]
