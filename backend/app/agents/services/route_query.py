"""比较交通工具返回的候选，标明估算依据并连接各路段。"""
import asyncio
import logging
from pydantic import BaseModel, ConfigDict, Field
from app.agents.contract import Agent, AgentExecutionError
from app.agents.schemas.transport import ModeSelection, TransportLeg, TransportPlanResult
from app.agents.schemas.travel_requirements import RequirementExtraction
from app.agents.tools.transport_tools import TransportTools, _coord, _haversine

logger = logging.getLogger(__name__)


class RouteQueryInput(BaseModel):
    model_config = ConfigDict(extra='forbid')
    travel_requirements: RequirementExtraction
    itinerary_days: list[dict] = Field(default_factory=list, max_length=14)
    scenic_locations: dict[str, dict] = Field(default_factory=dict)
    default_transfer_minutes: int = Field(default=30, ge=5)
    max_legs: int = Field(default=80, ge=1, le=100)
    blocked_routes: list[dict] = Field(default_factory=list, max_length=100)
    reused_legs: list[tuple[int, str, str]] = Field(default_factory=list, max_length=100)


class RouteQuery(Agent[RouteQueryInput, TransportPlanResult]):
    name = 'Transport'
    responsibility = '查询并比较城际/景点间路线，标明真实工具结果与估算数据来源。'
    input_schema = RouteQueryInput
    output_schema = TransportPlanResult
    prompt_file = 'transport_planning.txt'

    def __init__(self, llm, tools: TransportTools):
        super().__init__(llm)
        self.tools = tools

    async def execute(self, payload: dict) -> TransportPlanResult:
        try:
            request = self.input_schema.model_validate(payload)
            requirements = request.travel_requirements
            city = requirements.destination or ''
            ordered_legs = self._ordered_legs(request.itinerary_days, request.scenic_locations)
            legs_to_query = []
            origin_city = requirements.departure_city
            # 城际铁路由现有 MCP 交通工具查询，并保留原始来源记录。
            # 市内兴趣点路线接口使用已核验的坐标。
            reusable = set(request.reused_legs)
            legs_to_query.extend((left, right) for left, right in ordered_legs[:request.max_legs]
                if (left['day'], left['name'], right['name']) not in reusable)

            raw_legs = await asyncio.gather(*(
                self._research_leg(left, right, city, requirements) for left, right in legs_to_query))
            for (left, _), leg in zip(legs_to_query, raw_legs, strict=True):
                forbidden = {mode for row in request.blocked_routes
                    if row.get('origin') == leg['origin'] and row.get('destination') == leg['destination']
                    and row.get('day') in (None, leg['day']) and row.get('date') in (None, left.get('date'))
                    for mode in row.get('transport_modes', [])}
                if forbidden:
                    leg['alternatives'] = [row for row in leg['alternatives']
                        if row.get('transport_mode') not in forbidden
                        and row.get('duration_source', row.get('source')) in ('amap_mcp', 'rail_mcp')]
                    if not leg['alternatives']:
                        raise AgentExecutionError(self.name, '公告影响路段没有可核实的替代交通方案，不能声称已解除中断。')
            if not raw_legs:
                # 只有一个景点、没有景点间路段的行程同样有效。
                return TransportPlanResult(destination_city=city,
                    preferred_mode='',
                    data_notice='本行程没有连续交通路段需要查询。')

            if any(leg['alternatives'] for leg in raw_legs):
                try:
                    selection = await asyncio.wait_for(self.llm.structured(
                        'TransportRoute', self.prompt(), {
                            'destination_city': city,
                            'transport_preference': requirements.transport_preference,
                            'per_person_budget_cny': requirements.per_person_budget,
                            'traveler_count': requirements.traveler_count,
                            'time_preference': requirements.travel_style,
                            'legs': raw_legs,
                        }, ModeSelection,
                    ), timeout=15)
                    selection = selection if isinstance(selection, ModeSelection) else ModeSelection.model_validate(selection)
                except Exception as exc:
                    # 模型建议是可选项。
                    # 模型不可用时按偏好和费用从实际候选中选择。
                    logger.warning('Transport mode advice unavailable: error_type=%s', type(exc).__name__)
                    selection = ModeSelection(selected_modes=[], rationale='方式选择建议暂不可用，按出行偏好和已查询候选选择。')
            else:
                selection = ModeSelection(selected_modes=[], rationale='未取得真实路线候选，未让模型猜测交通方式。')
            selected_modes = list(selection.selected_modes)
            final_legs = []
            for index, raw in enumerate(raw_legs):
                alternatives = raw['alternatives']
                preferred = selected_modes[index] if index < len(selected_modes) else None
                chosen = next((row for row in alternatives if row['transport_mode'] == preferred), None)
                chosen = chosen or self._choose_fallback(alternatives, requirements.transport_preference)
                if not chosen:
                    chosen = self._estimate_leg(raw, request.default_transfer_minutes, requirements)
                final_legs.append(TransportLeg(
                    day=raw.get('day'), cost_basis=chosen.get('cost_basis', 'group'),
                    cost_formula=chosen.get('cost_formula', ''),
                    origin=raw['origin'], destination=raw['destination'],
                    transport_mode=chosen['transport_mode'],
                    distance=chosen.get('distance_km'), duration=chosen.get('duration_minutes'),
                    estimated_cost=chosen.get('estimated_cost_cny'),
                    route_description=chosen.get('route_description', ''),
                    source=chosen.get('source', 'unknown'),
                    distance_source=chosen.get('distance_source', chosen.get('source', 'unknown')),
                    duration_source=chosen.get('duration_source', chosen.get('source', 'unknown')),
                    cost_source=chosen.get('cost_source', 'unknown'),
                    alternatives=[self._as_option(row) for row in alternatives],
                    fetched_at=chosen.get('fetched_at'), notes=raw.get('notes', []),
                ))
            known_distances = [leg.distance for leg in final_legs if leg.distance is not None]
            known_durations = [leg.duration for leg in final_legs if leg.duration is not None]
            known_costs = [leg.estimated_cost for leg in final_legs if leg.estimated_cost is not None]
            return TransportPlanResult(
                destination_city=city, legs=final_legs,
                # 交通方式名称与选择理由有各自的长度限制。
                # 将 500 字的理由放入限 80 字的方式字段会导致查到数据后整个流程仍校验失败。
                preferred_mode=' / '.join(dict.fromkeys(leg.transport_mode for leg in final_legs)),
                selection_reason=selection.rationale,
                total_distance=round(sum(known_distances), 2) if known_distances else None,
                total_duration=sum(known_durations) if known_durations else None,
                total_estimated_cost=round(sum(known_costs), 2) if known_costs else None,
                data_notice=self._notice(final_legs) +
                    (' 城际车次由已装配的 12306 MCP 单独查询。' if origin_city and origin_city != city else ''),
            )
        except AgentExecutionError:
            raise
        except Exception as exc:
            from pydantic import ValidationError
            fields = ','.join('.'.join(map(str,e['loc'])) for e in exc.errors(include_input=False)[:8]) if isinstance(exc,ValidationError) else ''
            logger.warning('Transport planning failed: error_type=%s fields=%s', type(exc).__name__, fields)
            raise AgentExecutionError(self.name, '交通方案查询或比较失败',
                code=getattr(exc, 'code', None) or type(exc).__name__,
                retry_exhausted=getattr(exc, 'retry_exhausted', False)) from exc

    async def _research_leg(self, origin, destination, city, requirements):
        comparison = await self.tools.compare_transport_modes(origin, destination, city)
        # 这些方法是可独立替换的稳定工具接口。
        # 比较结果缺少距离时才补查，避免 get_distance 再次触发各交通方式的地图查询。
        distance = {'distance_km': None, 'source': 'unknown'}
        if not comparison or any(row.get('distance_km') is None for row in comparison):
            distance = await self.tools.get_distance(origin, destination, city)
        alternatives = []
        if not comparison and distance.get('distance_km') is not None:
            # 有坐标但地图路线服务不可用时，按直线距离和平均速度估算，并明确标注。
            straight = distance['distance_km']
            road_km = straight * 1.3
            for mode, speed in (('步行', 4.0), ('公交/地铁', 20.0), ('打车', 25.0), ('自驾', 30.0)):
                route_distance = straight if mode == '步行' else road_km
                quote = self.tools.estimate_transport_cost(
                    route_distance, mode, requirements.traveler_count or 1)
                alternatives.append({
                    'transport_mode': mode, 'distance_km': round(route_distance, 2),
                    'duration_minutes': max(1, round(route_distance/speed*60)),
                    'estimated_cost_cny': quote.get('cost_cny'),
                    'route_description': f'地图路线服务未返回路线；按{speed:g}公里/小时平均速度与坐标距离估算，非实时路线。',
                    'source': 'planning_estimate', 'distance_source': 'planning_estimate',
                    'duration_source': 'planning_estimate', 'cost_source': quote.get('source', 'unknown'),
                    'cost_formula': quote.get('formula', ''),
                    'fetched_at': None,
                })
        for row in comparison:
            enriched = dict(row)
            if enriched.get('distance_km') is None:
                enriched['distance_km'] = distance.get('distance_km')
                enriched['distance_source'] = distance.get('source', 'unknown')
                if enriched.get('source') == 'unknown' and distance.get('source'):
                    enriched['source'] = distance['source']
            if enriched.get('estimated_cost_cny') is None and enriched.get('distance_km') is not None:
                quote = self.tools.estimate_transport_cost(
                    enriched['distance_km'], enriched['transport_mode'], requirements.traveler_count or 1)
                enriched['estimated_cost_cny'] = quote['cost_cny']
                enriched['cost_source'] = quote['source']
                enriched['cost_formula'] = quote.get('formula', '')
                if enriched.get('source') == 'amap_mcp':
                    enriched['route_description'] += ' 费用为估算：'+quote['basis']
                else:
                    enriched['source'] = quote['source']
                    enriched['route_description'] = quote['basis']
            duration = enriched.get('duration_minutes')
            if duration is None:
                duration_info = await self.tools.get_travel_duration(
                    origin, destination, city, enriched['transport_mode'])
                enriched['duration_minutes'] = duration_info.get('duration_minutes')
                enriched['duration_source'] = duration_info.get('source', 'unknown')
                if duration_info.get('source') == 'amap_mcp':
                    enriched['source'] = 'amap_mcp'
            alternatives.append(enriched)
        if not any(row['transport_mode'] == '公交/地铁' and row.get('duration_minutes') is not None for row in alternatives):
            start, end = _coord(origin), _coord(destination)
            if start and end:
                road = _haversine(start, end) * 1.3
                quote = self.tools.estimate_transport_cost(road, '公交/地铁', requirements.traveler_count or 1)
                alternatives.append({
                    'transport_mode': '公交/地铁', 'distance_km': round(road, 2),
                    'duration_minutes': max(1, round(road / 20 * 60)),
                    'estimated_cost_cny': quote.get('cost_cny'),
                    'route_description': '公共交通路线待核实；按景点坐标与20公里/小时平均速度估算。',
                    'source': 'planning_estimate', 'distance_source': 'planning_estimate',
                    'duration_source': 'planning_estimate', 'cost_source': quote.get('source', 'unknown'),
                    'cost_formula': quote.get('formula', ''), 'fetched_at': None,
                })
        return {
            'origin': origin.get('name', ''), 'destination': destination.get('name', ''),
            'day': origin.get('day'),
            'alternatives': alternatives,
            'notes': [] if alternatives else ['未取得真实路线，后续仅按规划缓冲估算时间。'],
        }

    @staticmethod
    def _ordered_legs(days, locations):
        legs = []
        for day in sorted(days, key=lambda row: row.get('day', 0)):
            stops = []
            activities = day.get('activities', [])
            for activity in sorted(activities, key=lambda row: row.get('start_time', '')):
                if activity.get('activity_type') != 'attraction' or not activity.get('attraction_id'):
                    continue
                ident = str(activity['attraction_id'])
                location = locations.get(ident, {})
                stops.append({
                    'day': day.get('day'),
                    'date': day.get('date') or activity.get('date'),
                    'id': ident, 'name': activity.get('activity_name', ''),
                    'address': activity.get('location') or location.get('address', ''),
                    'location': location.get('location'),
                    'city': location.get('city'),
                })
            # 同一天重复的兴趣点不产生零长度路段，路段也不会跨越不同日期或过夜停留。
            unique = list({stop['id']: stop for stop in reversed(stops)}.values())[::-1]
            legs.extend(zip(unique, unique[1:]))
        return legs

    @staticmethod
    def _choose_fallback(options, preference):
        if not options:
            return None
        preference = (preference or '').lower()
        if any(word in preference for word in ('步行', 'walking')):
            preferred = next((row for row in options if row['transport_mode'] == '步行'), None)
        elif any(word in preference for word in ('地铁', '公交', '公共交通')):
            preferred = next((row for row in options if row['transport_mode'] == '公交/地铁'), None)
        elif any(word in preference for word in ('打车', '出租')):
            preferred = next((row for row in options if row['transport_mode'] == '打车'), None)
        elif any(word in preference for word in ('自驾', '开车')):
            preferred = next((row for row in options if row['transport_mode'] == '自驾'), None)
        else:
            preferred = None
        if preferred:
            return preferred
        return min(options, key=lambda row: (
            row.get('estimated_cost_cny') if row.get('estimated_cost_cny') is not None else float('inf'),
            row.get('duration_minutes') if row.get('duration_minutes') is not None else float('inf'),
        ))

    def _estimate_leg(self, raw, default_minutes, requirements):
        return {'transport_mode': '未知', 'distance_km': None,
                'duration_minutes': default_minutes, 'estimated_cost_cny': None,
                'route_description': '未取得真实路线；转场时间仅按系统默认缓冲估算。',
                'source': 'unknown', 'distance_source': 'unknown',
                'duration_source': 'planning_estimate', 'cost_source': 'unknown', 'fetched_at': None}

    @staticmethod
    def _as_option(row):
        from app.agents.schemas.transport import TransportOption
        source = row.get('source', 'unknown')
        return TransportOption(
            transport_mode=row['transport_mode'], distance=row.get('distance_km'),
            duration=row.get('duration_minutes'), estimated_cost=row.get('estimated_cost_cny'),
            route_description=row.get('route_description', ''), source=source,
            distance_source=row.get('distance_source', source),
            duration_source=row.get('duration_source', source),
            cost_source=row.get('cost_source', 'unknown'),
            fetched_at=row.get('fetched_at'),
        )

    @staticmethod
    def _notice(legs):
        real = sum(leg.source in ('amap_mcp', 'rail_mcp') for leg in legs)
        estimates = sum(leg.source == 'planning_estimate' for leg in legs)
        return f'共{len(legs)}段路线，其中{real}段有真实工具路线，{estimates}段为估算；未取得实时路况、票价或班次时不会冒充实时数据。'
