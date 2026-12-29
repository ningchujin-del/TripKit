"""根据酒店 MCP 查询结果和出行预算推荐酒店。"""
import asyncio
import logging
from pydantic import BaseModel, ConfigDict, Field
from app.agents.contract import Agent, AgentExecutionError
from app.agents.schemas.destination import DestinationResearchResult
from app.agents.schemas.hotel import HotelPlanResult, HotelRecommendation, HotelSelection
from app.agents.schemas.travel_requirements import RequirementExtraction
from app.agents.tools.hotel_tools import HotelTools

logger = logging.getLogger(__name__)


class HotelSelectionInput(BaseModel):
    model_config = ConfigDict(extra='forbid')
    travel_requirements: RequirementExtraction
    destination_info: DestinationResearchResult
    itinerary_days: list[dict] = Field(default_factory=list, max_length=14)
    user_input: str = Field(default='', max_length=4000)
    hotel_query_status: dict = Field(default_factory=dict)
    max_candidates: int = Field(default=20, ge=1, le=30)


class HotelSelectionService(Agent[HotelSelectionInput, HotelPlanResult]):
    name = 'Hotel'
    responsibility = '基于实际酒店套餐查询、景点位置和用户预算推荐住宿，不声称有房或可预订。'
    input_schema = HotelSelectionInput
    output_schema = HotelPlanResult
    prompt_file = 'hotel_recommendation.txt'

    def __init__(self, llm, tools: HotelTools):
        super().__init__(llm)
        self.tools = tools

    async def execute(self, payload: dict) -> HotelPlanResult:
        try:
            request = self.input_schema.model_validate(payload)
            req = request.travel_requirements
            city = req.destination or ''
            if not city:
                raise AgentExecutionError(self.name, '缺少目的地，无法查询住宿。')
            if req.travel_days <= 1:
                return HotelPlanResult(destination=city, status='unavailable',
                    data_notice='本次行程为单日行程，无需安排过夜住宿。')
            requirements = {
                'destination': city, 'departure': req.travel_date.isoformat() if req.travel_date else '',
                'days': req.travel_days, 'people': req.traveler_count or 1,
                'budget': req.per_person_budget or 0,
            }
            search = await self.tools.search_hotels(requirements)
            raw_hotels = search.get('hotels', [])
            if not raw_hotels:
                return HotelPlanResult(destination=city, status='unavailable',
                    data_notice=search.get('notice') or '没有取得可核验的酒店参考报价。库存状态未知。')

            attractions = self._main_attractions(request)
            candidate_rows = raw_hotels[:request.max_candidates]
            details = await asyncio.gather(*(self.tools.get_hotel_detail(row['id']) for row in candidate_rows))
            verified_candidates = [detail['hotel'] for detail in details
                                   if detail.get('status') == 'verified_package_reference' and detail.get('hotel')]
            if verified_candidates:
                candidate_rows = verified_candidates
            comparisons = await self.tools.compare_hotels(candidate_rows, attractions)
            comparison_by_id = {row['id']: row for row in comparisons}
            candidates = []
            for hotel in candidate_rows:
                comparison = comparison_by_id.get(hotel['id'], hotel)
                quote = self.tools.estimate_accommodation_cost(hotel, requirements)
                package_nights = hotel.get('package_nights')
                nightly = round(hotel['price_cny']/package_nights, 2) if package_nights else None
                candidates.append({**hotel, **comparison, 'stay_estimate': quote,
                                   'price_per_night': nightly,
                                   'within_total_budget': bool(quote and quote['group_total_cny'] <= req.total_budget)
                                       if req.total_budget is not None else None})

            # 有报价满足明确的出行预算时按预算筛选。
            # 全部超出时保留选项并提示超支。
            affordable = [row for row in candidates if row['within_total_budget']]
            filtered = len(candidates)-len(affordable)
            pool = affordable or candidates
            selection = await self.llm.structured(
                'Accommodation', self.prompt(), {
                    'requirements': req.model_dump(mode='json'),
                    'stay_nights': max(0, req.travel_days-1),
                    'hotel_preference': req.accommodation_preference,
                    'travel_style': req.travel_style,
                    'attraction_route': [row.model_dump(mode='json') if hasattr(row, 'model_dump') else row
                                         for row in attractions],
                    'hotel_candidates': [self._compact(row) for row in pool],
                    'hotel_queries': request.hotel_query_status,
                    'budget_filtered_count': filtered,
                }, HotelSelection,
            )
            selection = selection if isinstance(selection, HotelSelection) else HotelSelection.model_validate(selection)
            allowed = {row['id']: row for row in pool}
            ranked_ids = list(dict.fromkeys(ident for ident in selection.ranked_hotel_ids if ident in allowed))
            # 模型只能从原有候选中选择且须保留至少一项。
            # 程序兜底时优先选择全程费用最低的酒店，同价时再比较到景点的距离。
            if not ranked_ids:
                ranked_ids = [row['id'] for row in sorted(pool, key=self._fallback_key)]
            ranked = [allowed[ident] for ident in ranked_ids[:10]]
            recommendations = [self._recommendation(row) for row in ranked]
            chosen = recommendations[0] if recommendations else None
            notes = []
            if filtered:
                notes.append(f'{filtered} 个住宿方案的完整住宿估算超过本次总预算；若无方案低于预算，超预算候选仅供比较。')
            if any(row.price_per_night is None for row in recommendations):
                notes.append('部分套餐未说明住宿晚数，因此无法可靠折算每晚价格。')
            if any(row.transport_accessibility_source == 'unknown' for row in recommendations):
                notes.append('部分酒店/景点坐标或交通信息不足，交通便利度未知。')
            return HotelPlanResult(
                destination=city, status='available' if recommendations else 'unavailable',
                hotel_name=chosen.hotel_name if chosen else '',
                location=chosen.location if chosen else '',
                price_per_night=chosen.price_per_night if chosen else None,
                distance_to_attractions=chosen.distance_to_attractions if chosen else {},
                transport_accessibility=chosen.transport_accessibility if chosen else '未知',
                advantages=chosen.advantages if chosen else [],
                disadvantages=chosen.disadvantages if chosen else [],
                source=chosen.source if chosen else 'unknown',
                recommendations=recommendations,
                selected_hotel_id=chosen.hotel_id if chosen else '',
                stay_estimate=chosen.stay_estimate if chosen else None,
                data_notice='酒店信息来自实际套餐搜索或地图 POI 查询；没有实时库存数据，房态及能否预订均未知。'
                    + (' ' + ' '.join(notes) if notes else '')
                    + (' ' + search.get('notice', '') if search.get('notice') else ''),
            )
        except AgentExecutionError:
            raise
        except Exception as exc:
            logger.warning('Hotel recommendation failed: error_type=%s', type(exc).__name__)
            raise AgentExecutionError(self.name, '住宿查询或方案比较失败',
                code=getattr(exc, 'code', None) or type(exc).__name__,
                retry_exhausted=getattr(exc, 'retry_exhausted', False)) from exc

    @staticmethod
    def _main_attractions(request):
        if request.itinerary_days:
            output = []
            seen = set()
            for day in sorted(request.itinerary_days, key=lambda row: row.get('day', 0)):
                for activity in day.get('activities', []):
                    if activity.get('activity_type') == 'attraction':
                        ident = str(activity.get('attraction_id') or '')
                        if ident and ident not in seen:
                            seen.add(ident)
                            output.append({'attraction_id': ident,
                                'attraction_name': activity.get('activity_name', ''),
                                'location': activity.get('location', '')})
            if output:
                return output[:12]
        return [{'attraction_id': row.attraction_id, 'attraction_name': row.attraction_name,
                 'location': row.location.model_dump(mode='json')}
                for row in request.destination_info.attractions[:12]]

    @staticmethod
    def _compact(row):
        return {key: row.get(key) for key in (
            'id', 'name', 'city', 'address', 'package_name', 'price_cny',
            'package_nights', 'valid_until', 'source', 'fetched_at',
            'price_per_night', 'stay_estimate', 'distance_to_attractions',
            'transport_accessibility', 'transport_accessibility_source',
            'within_total_budget', 'amenities', 'category',
        )}

    @staticmethod
    def _fallback_key(row):
        quote = row.get('stay_estimate') or {}
        distances = [value for value in row.get('distance_to_attractions', {}).values() if value is not None]
        return (not row.get('within_total_budget'),
                quote.get('group_total_cny', float('inf')),
                min(distances) if distances else float('inf'), row['id'])

    @staticmethod
    def _recommendation(row):
        quote = row.get('stay_estimate')
        distances = row.get('distance_to_attractions', {})
        known_distances = [value for value in distances.values() if value is not None]
        advantages = []
        disadvantages = []
        if row.get('within_total_budget'):
            advantages.append('按当前人数和完整住宿晚数估算，住宿费用未超过用户总预算。')
        elif row.get('within_total_budget') is False:
            disadvantages.append('当前完整住宿费用估算超过用户总预算。')
        if known_distances:
            nearest = min(known_distances)
            advantages.append(f'距最近已规划景点约 {nearest:.2f} 公里（坐标直线距离）。')
        else:
            disadvantages.append('酒店或景点坐标不足，无法计算到景点的距离。')
        if row.get('package_nights'):
            advantages.append(f"已取得约 {row['package_nights']} 晚套餐参考价，折合每房每晚 ¥{row['price_per_night']:.2f}。")
        else:
            disadvantages.append('套餐未提供可确认的住宿晚数，无法折算每晚价格。')
        disadvantages.append('实时房态、房型容量、入住日期可售性及额外收费均未核实。')
        tier, tier_basis = _tier(row.get('price_per_night'))
        location = row.get('address') or row.get('location_info', {}).get('address') or row.get('city', '')
        source = row.get('source', 'meituan_hotel')
        return HotelRecommendation(
            hotel_id=row['id'], hotel_name=row['name'], location=location,
            price_per_night=row.get('price_per_night'),
            price_type='package_reference_equivalent' if row.get('price_per_night') is not None else 'unknown',
            package_price=row.get('price_cny'), package_nights=row.get('package_nights'),
            stay_estimate=quote,
            distance_to_attractions=distances,
            transport_accessibility=row.get('transport_accessibility', '未知'),
            transport_accessibility_source=row.get('transport_accessibility_source', 'unknown'),
            advantages=advantages, disadvantages=disadvantages,
            lodging_tier=tier, lodging_tier_basis=tier_basis,
            source=source, fetched_at=row.get('fetched_at'),
            notes=[row.get('notice', '套餐参考价；不是指定日期的可售报价。')],
        )


def _tier(price):
    if price is None:
        return '未分类', '缺少可折算的每晚价格。'
    if price < 300:
        return '经济型参考', '仅按套餐折算参考价划分，不代表酒店官方档次或星级。'
    if price < 800:
        return '舒适型参考', '仅按套餐折算参考价划分，不代表酒店官方档次或星级。'
    return '高档型参考', '仅按套餐折算参考价划分，不代表酒店官方档次或星级。'
