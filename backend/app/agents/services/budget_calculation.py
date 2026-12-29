"""由程序计算旅行预算，模型只提供优化建议。"""
import asyncio
import logging
from datetime import date, timedelta
from pydantic import BaseModel, ConfigDict, Field
from app.agents.contract import PROMPT_DIR
from app.agents.schemas.budget import BudgetAdvice, BudgetPlanResult, CostBreakdown, DailyBudget
from app.agents.schemas.travel_requirements import RequirementExtraction
from app.agents.services.budget_provenance import BudgetLedger, evidence, scenic_evidence, rail_references
from app.agents.tools.hotel_pricing import estimate_stay, city_key
from app.core.agent_policy import cost_policy

logger = logging.getLogger(__name__)


class BudgetCalculationInput(BaseModel):
    model_config = ConfigDict(extra='forbid')
    travel_requirements: RequirementExtraction
    itinerary: dict = Field(default_factory=dict)
    accommodation: dict = Field(default_factory=dict)
    food: dict = Field(default_factory=dict)
    transport_plan: dict = Field(default_factory=dict)
    transport_fallback: dict = Field(default_factory=dict)
    knowledge_sources: list[dict] = Field(default_factory=list, max_length=100)
    budget_revision: int = Field(default=0, ge=0, le=12)


class BudgetCalculation:
    """程序计算账本，账本生成后可另取优化建议。"""

    def __init__(self, llm):
        self.llm = llm

    async def advise(self, result, request):
        """根据已完成的账本提出建议，保留原始价格与合计金额。"""
        try:
            advice = await asyncio.wait_for(self.llm.structured(
                'Budget', (PROMPT_DIR/'budget_optimization.txt').read_text(encoding='utf-8'), {
                    'requirements': request.travel_requirements.model_dump(mode='json'),
                    'fixed_constraints': {
                        'nights': max(0, request.travel_requirements.travel_days-1),
                        'per_person_budget_cny': request.travel_requirements.per_person_budget or 0,
                        'total_budget_cny': result.total_budget,
                        'currency': 'CNY',
                    },
                    # 费用来源直接从不可变账本生成，模型提出建议时只需读取准确的合计金额。
                    'calculated_budget': result.model_dump(mode='json', exclude={'line_items'}),
                    'accommodation_options': request.accommodation.get('hotel_recommendations', []),
                    'scenic_options': request.itinerary.get('candidate_attractions', []),
                    'food_preferences': request.travel_requirements.food_preference,
                    'dietary_constraints': request.travel_requirements.dietary_constraints,
                }, BudgetAdvice,
            ), timeout=20)
            advice = advice if isinstance(advice, BudgetAdvice) else BudgetAdvice.model_validate(advice)
            allowed = list(dict.fromkeys(advice.optimization_suggestions+advice.priority_notes))[:20]
            result.optimization_suggestions = allowed or self._deterministic_suggestions(result, request)
            return result
        except Exception as exc:
            # 预算建议是可选项。
            # 网络、上下文或模型故障时，保留程序已校验的金额，避免重复付费查询。
            logger.warning('Budget advice unavailable; using calculated budget: error_type=%s', type(exc).__name__)
            result.optimization_suggestions = self._deterministic_suggestions(result, request)
            result.advice_status = 'fallback'
            result.advice_notice = '预算金额已由程序核算；模型优化建议暂不可用，已采用基于费用明细的规则建议。'
            return result

    @classmethod
    def calculate(cls, request: BudgetCalculationInput) -> BudgetPlanResult:
        req = request.travel_requirements
        people, days = req.traveler_count or 1, req.travel_days or 1
        per_person_budget = req.per_person_budget
        total_budget = req.total_budget or ((per_person_budget or 0)*people)
        dates = [req.travel_date+timedelta(days=index) for index in range(days)] if req.travel_date else [date.today()+timedelta(days=index) for index in range(days)]
        day_values = [dict(transport=0., hotel=0., ticket=0., food=0., other=0.,
                           sources={key: [] for key in ('transport','hotel','ticket','food','other')},
                           notes=[]) for _ in range(days)]
        notes = []
        ledger = BudgetLedger(dates, people)

        # 酒店费用由服务端计算。
        # 美团套餐的日期可用性和入住人数未知，因此套餐价格仍按估算处理。
        accommodation = request.accommodation
        quote = accommodation.get('price_calculation')
        if quote:
            allocations = quote.get('nightly_allocations') or []
            for index in range(min(days-1, len(allocations))):
                day_values[index]['hotel'] += float(allocations[index])*people
                day_values[index]['sources']['hotel'].append('estimate')
                hotel = next((h for h in accommodation.get('hotels', []) if h.get('id') == quote.get('hotel_id')), {})
                ledger.add('hotel', index, quote.get('hotel_name') or '住宿参考', float(allocations[index])*people,
                    'estimate', f"原价 {quote.get('price_cny')} 元 × {quote.get('rooms')} 间 × {quote.get('units_per_room')} 份；本晚分摊 {float(allocations[index])*people:.2f} 元",
                    [evidence(quote.get('source') or hotel.get('source') or 'unknown', 'accommodation.price_calculation.price_cny',
                        amount=quote.get('price_cny'), row=quote, tool=quote.get('source_tool') or '',
                        record_id=quote.get('hotel_id'), note=hotel.get('package_name') or quote.get('price_kind') or '')],
                    notice=quote.get('notice') or '套餐参考价；人数、房间数及指定日期入住条件尚未核实。')
            for index in range(len(allocations), days-1):
                ledger.add('hotel', index, '住宿报价缺失', None, 'unknown', '没有本晚价格分摊记录')
            notes.append(quote.get('notice') or '住宿按来源参考价和房间分摊估算，指定日期房态及额外费用待核实。')
        elif days > 1:
            nightly_pp = accommodation.get('per_person_night_cny')
            if nightly_pp is not None and float(nightly_pp) > 0:
                for index in range(days-1):
                    day_values[index]['hotel'] += float(nightly_pp)*people
                    day_values[index]['sources']['hotel'].append(
                        'estimate' if accommodation.get('price_estimate_source') == 'planning_estimate' else 'mixed')
                    ledger.add('hotel', index, '住宿规划估算', float(nightly_pp)*people, 'estimate',
                        f'{float(nightly_pp):g} 元/人/晚 × {people} 人',
                        [evidence('planning_estimate', 'accommodation.per_person_night_cny', amount=float(nightly_pp),
                                  note='住宿智能体估算；未取得可核对酒店原始报价')])
                notes.append('住宿采用规划估算金额，非酒店实时报价；库存未知。')
            else:
                for index in range(days-1):
                    day_values[index]['sources']['hotel'].append('unknown')
                    day_values[index]['notes'].append('住宿费用未知，需补充报价或预算估算。')
                    ledger.add('hotel', index, '住宿费用待确认', None, 'unknown', '未取得报价或规划估算')
                notes.append('没有有效住宿报价或估算，住宿费用未知，暂未计入总额。')

        # 餐饮记录按人计价，计算总额时需乘以人数。
        food_plan = request.food
        meal_days = [meal for meal in food_plan.get('daily_meals', [])
                     if meal.get('reason_code') != 'not_scheduled']
        if food_plan.get('cost_source') == 'budget_estimate' and not any(
                meal.get('estimated_cost_per_person') is not None for meal in meal_days):
            meal_days = []
        if meal_days:
            for meal in meal_days:
                day_index = int(meal.get('day', 1))-1
                if not 0 <= day_index < days:
                    continue
                amount = meal.get('estimated_cost_per_person')
                if amount is None or meal.get('cost_source') == 'unknown':
                    day_values[day_index]['sources']['food'].append('unknown')
                    day_values[day_index]['notes'].append('一餐价格未知，未计入已知费用。')
                    ledger.add('food', day_index, meal.get('restaurant_name') or meal.get('meal_type') or '餐食', None,
                               'unknown', meal.get('recommended_reason') or '未取得餐费金额',
                               [evidence(meal.get('source') or 'unknown', 'food.daily_meals',
                                         row=meal, record_id=meal.get('restaurant_id'))])
                    continue
                day_values[day_index]['food'] += float(amount)*people
                source = 'verified_reference' if meal.get('cost_source') == 'verified_record' else 'estimate'
                day_values[day_index]['sources']['food'].append(source)
                restaurant = next((r for r in food_plan.get('restaurants', [])
                    if r.get('restaurant_id') and r.get('restaurant_id') == meal.get('restaurant_id')), {})
                if source == 'verified_reference' and (restaurant.get('average_cost') is None or
                        abs(float(restaurant['average_cost'])-float(amount)) > .01):
                    source = 'unknown'
                    day_values[day_index]['sources']['food'][-1] = source
                provider = (restaurant.get('source') or meal.get('source') or 'unknown') if source == 'verified_reference' else 'planning_estimate'
                if source == 'unknown':
                    provider = 'unknown'
                ledger.add('food', day_index, (meal.get('restaurant_name') or '用餐地点待定')+' · '+str(meal.get('meal_type') or '餐食'),
                    float(amount)*people if source != 'unknown' else None, source,
                    f'{float(amount):g} 元/人 × {people} 人' if source != 'unknown' else '餐费来源未经验证',
                    [evidence(provider, 'food.restaurants.average_cost' if source == 'verified_reference' else 'food.daily_meals.estimated_cost_per_person',
                        amount=float(amount), row=restaurant if source == 'verified_reference' else {},
                        record_id=meal.get('restaurant_id'), tool=(restaurant.get('source_detail') or '') if source == 'verified_reference' else '',
                        note='餐厅人均消费参考，非本次菜单结算价' if source == 'verified_reference' else '美食智能体上游金额；未匹配餐厅原始报价，不能将餐厅检索来源当作餐费来源')],
                    notice='餐厅实际营业状态及本次消费价格待核实。')
            if any(meal.get('current_open_status', 'unknown') == 'unknown' for meal in meal_days):
                notes.append('餐厅实时营业状态未知；餐费中的预算估算不代表餐厅报价。')
        elif request.food.get('estimated_cost_per_person') is not None:
            food_cost = float(request.food['estimated_cost_per_person'])/days*people
            for index,row in enumerate(day_values):
                row['food'] += food_cost
                row['sources']['food'].append('estimate')
                ledger.add('food', index, '每日餐饮估算', food_cost, 'estimate',
                    f"全程人均餐费 {request.food['estimated_cost_per_person']} 元 ÷ {days} 天 × {people} 人",
                    [evidence('planning_estimate', 'food.estimated_cost_per_person', amount=float(request.food['estimated_cost_per_person']))])
            notes.append('餐费按 Food Agent 提供的人均估算均摊到每日。')
        else:
            for index,row in enumerate(day_values):
                row['sources']['food'].append('unknown')
                ledger.add('food', index, '餐饮费用待确认', None, 'unknown', '未取得餐费报价或估算')
            notes.append('没有餐厅报价或餐费估算，餐饮费用未知，暂未计入总额。')

        # 行程渲染器按每人每次游览计算景点门票。
        from app.agents.services.ticket_evidence import ticket_price
        attractions = {str(row.get('id')): row for row in request.itinerary.get('candidate_attractions', [])}
        schedules = request.itinerary.get('days', [])
        if not schedules:
            notes.append('没有完整逐日行程；门票费用仅根据可用行程字段核算。')
        for schedule in schedules:
            day_index = int(schedule.get('day', 1))-1
            if not 0 <= day_index < days:
                continue
            for visit in schedule.get('visits', []):
                attraction = attractions.get(str(visit.get('attraction_id')))
                if attraction is None:
                    continue
                price, source = ticket_price(attraction)
                if price is not None:
                    day_values[day_index]['ticket'] += float(price)*people
                    day_values[day_index]['sources']['ticket'].append(source)
                    refs = ([evidence('planning_estimate', 'candidate_attractions.ticket_cny', amount=price,
                                      row=attraction, record_id=attraction.get('id'))]
                            if source == 'estimate' else scenic_evidence(attraction, request.knowledge_sources))
                    ledger.add('ticket', day_index, attraction.get('name') or '景点门票', float(price)*people,
                        source, f'{float(price):g} 元/人 × {people} 人', refs,
                        notice='规划估算，门票价格待核实。' if source == 'estimate'
                        else '来自检索资料的门票参考，优惠、预约与出行日期适用性需核实。')
                else:
                    day_values[day_index]['sources']['ticket'].append('unknown')
                    day_values[day_index]['notes'].append(
                        f"{attraction.get('name', '景点')}门票未知，未按免费计入；出行前需核实。")
                    ledger.add('ticket', day_index, attraction.get('name') or '景点门票', None, 'unknown',
                        '门票未知，不按免费处理', scenic_evidence(attraction, request.knowledge_sources))

        # 优先使用每个路段的费用明细。
        # 工具返回的出租车或驾车费通常按全团计，公共交通费通常按人估算。
        # 有明确计价口径时以适配器返回为准。
        transport_plan = request.transport_plan
        legs = transport_plan.get('legs', [])
        if legs:
            for index, leg in enumerate(legs):
                amount = leg.get('estimated_cost')
                day_index = max(0, min(days-1, int(leg.get('day') or 1)-1))
                if amount is None:
                    day_values[day_index]['sources']['transport'].append('unknown')
                    ledger.add('transport', day_index, f"{leg.get('origin')} → {leg.get('destination')}", None,
                        'unknown', '路线工具未提供费用，未将距离或耗时当作报价',
                        [evidence(leg.get('source') or 'unknown', 'transport_plan.legs.estimated_cost', row=leg,
                                  note='该来源仅提供路线，费用未知')])
                    continue
                basis = leg.get('cost_basis', 'group')
                amount = float(amount) if basis == 'group' else float(amount)*people
                day_values[day_index]['transport'] += amount
                day_values[day_index]['sources']['transport'].append(
                    'verified_reference' if leg.get('cost_source') in ('amap_mcp', 'rail_mcp')
                    else 'estimate' if leg.get('cost_source') == 'planning_estimate' else 'unknown')
                cost_provider = leg.get('cost_source') or 'unknown'
                source_kind = 'verified_reference' if cost_provider in ('amap_mcp','rail_mcp') else 'estimate' if cost_provider == 'planning_estimate' else 'unknown'
                refs = [evidence(cost_provider, f'transport_plan.legs[{index}].estimated_cost',
                    amount=float(leg['estimated_cost']), row=leg, record_id=f'leg:{index}',
                    note=leg.get('route_description') or '')]
                if leg.get('distance_source') == 'amap_mcp' and cost_provider != 'amap_mcp':
                    refs.append(evidence('amap_mcp', f'transport_plan.legs[{index}].distance', row=leg,
                        note=f"高德路线距离 {leg.get('distance')} 公里；提供路线依据，不代表高德车费报价"))
                ledger.add('transport', day_index, f"{leg.get('origin')} → {leg.get('destination')} · {leg.get('transport_mode')}",
                    amount, source_kind, f"{float(leg['estimated_cost']):g} 元"+(' × '+str(people)+' 人' if basis != 'group' else '（团队费用，不重复乘人数）'),
                    refs, notice=(leg.get('cost_formula') or '')+' '+(leg.get('route_description') or ''))
            notes.append('交通费用按路线段结果合计；未返回费用的路线段不计入已知金额。')
        elif request.transport_fallback.get('daily_cny') is not None:
            amount = float(request.transport_fallback['daily_cny'])*people
            for index, row in enumerate(day_values):
                row['transport'] += amount
                row['sources']['transport'].append('estimate')
                ledger.add('transport', index, '每日市内交通估算', amount, 'estimate',
                    f"{float(request.transport_fallback['daily_cny']):g} 元/人/天 × {people} 人",
                    [evidence('planning_estimate', 'transport.daily_cny', amount=float(request.transport_fallback['daily_cny']),
                              note='费用策略提供的市内交通日估算')])
            notes.append('交通费用按市内人均日估算乘人数计算；未查询到的城际票价待确认。')
        else:
            for index,row in enumerate(day_values):
                row['sources']['transport'].append('unknown')
                ledger.add('transport', index, '市内交通费用待确认', None, 'unknown', '未取得路线费用或规划估算')
            notes.append('没有路线段报价或日交通估算，交通费用未知，暂未计入总额。')

        # 其他费用是明确列出的机动预算，属于估算。
        contingency = cost_policy.get().contingency_ratio
        for index,row in enumerate(day_values):
            subtotal = row['transport']+row['hotel']+row['ticket']+row['food']
            row['other'] = round(subtotal*contingency, 2)
            row['sources']['other'].append('estimate')
            ledger.add('other', index, '机动预留金', row['other'], 'estimate', f'{subtotal:.2f} 元已计费用 × {contingency:.2%}',
                [evidence('planning_estimate', 'budget.contingency_rate', note='按费用策略计算机动预留')])
        notes.append(f'其他消费按当日已计费用的 {contingency:.2%} 作为机动预留估算。')
        journey = request.transport_fallback.get('intercity_plan') or {}
        rail = request.transport_fallback.get('rail_plan') or {}
        if journey.get('required') or rail.get('origin') and rail.get('origin') != req.destination:
            rail_references(ledger, rail, people)
        ledger.finalize(day_values)

        totals = {key: round(sum(row[key] for row in day_values), 2)
                  for key in ('transport', 'hotel', 'ticket', 'food', 'other')}
        estimated_total = round(sum(totals.values()), 2)
        per_person = round(estimated_total/people, 2)
        daily = []
        for index, row in enumerate(day_values):
            category = {}
            for key in totals:
                sources = row['sources'][key]
                category[key] = CostBreakdown(
                    amount=round(row[key], 2), per_person=round(row[key]/people, 2),
                    source=_source_kind(sources), notes=list(dict.fromkeys(row['notes'])) if key == 'other' else [],
                    line_item_ids=ledger.ids(key, index),
                )
            daily_total = round(sum(row[key] for key in totals), 2)
            daily.append(DailyBudget(
                day=index+1, date=dates[index],
                transport_cost=category['transport'], hotel_cost=category['hotel'],
                ticket_cost=category['ticket'], food_cost=category['food'], other_cost=category['other'],
                estimated_total_cost=daily_total, per_person_cost=round(daily_total/people, 2),
            ))
        cost_breakdowns = {
            key: CostBreakdown(amount=totals[key], per_person=round(totals[key]/people, 2),
                               source=_source_kind([source for row in day_values for source in row['sources'][key]]),
                               notes=[], line_item_ids=ledger.ids(key))
            for key in totals
        }
        remaining = round(total_budget-estimated_total, 2)
        result = BudgetPlanResult(
            total_budget=round(total_budget, 2), estimated_total_cost=estimated_total,
            per_person_cost=per_person,
            transport_cost=cost_breakdowns['transport'], hotel_cost=cost_breakdowns['hotel'],
            ticket_cost=cost_breakdowns['ticket'], food_cost=cost_breakdowns['food'],
            other_cost=cost_breakdowns['other'], remaining_budget=remaining,
            is_over_budget=estimated_total > total_budget+0.01,
            optimization_suggestions=[], daily_costs=daily,
            budget_revision=request.budget_revision, calculation_notes=notes,
            line_items=ledger.items,
        )
        return result

    @staticmethod
    def _deterministic_suggestions(result, request):
        suggestions = []
        if result.is_over_budget:
            if result.hotel_cost.amount:
                suggestions.append('住宿费用占用预算较多，可比较更低价酒店方案或调整住宿区域。')
            if result.ticket_cost.amount:
                suggestions.append('可优先保留与兴趣匹配度高的景点，减少高门票项目。')
            if result.transport_cost.amount:
                suggestions.append('可优先选择公共交通并把同区域景点安排在同一天。')
            if result.food_cost.amount:
                suggestions.append('可调整用餐档位，但需继续遵守饮食禁忌。')
        else:
            suggestions.append(f'当前已知费用低于预算，剩余 ¥{result.remaining_budget:.2f}；未知票价和未查询费用仍需预留。')
        if result.ticket_cost.source in ('estimate', 'mixed', 'unknown'):
            suggestions.append('部分门票金额不完整，出行前核实后重新计算。')
        return suggestions


def _source_kind(sources):
    all_sources = set(sources)
    values = {value for value in all_sources if value != 'unknown'}
    if not values:
        return 'unknown'
    if values == {'verified_reference'} and 'unknown' not in all_sources:
        return 'verified_reference'
    if values == {'estimate'} and 'unknown' not in all_sources:
        return 'estimate'
    return 'mixed'



def affordable_accommodation(state, other_cost):
    req = state['requirements']
    if req.get('accommodation_preference') or req.get('notes'):
        return None
    accommodation = state.get('accommodation') or {}
    recommendations = {row['hotel_id']: row for row in accommodation.get('hotel_recommendations', [])}
    candidates = []
    for row in accommodation.get('hotels', []):
        if row.get('id') not in recommendations or city_key(row.get('city', '')) != city_key(req['destination']):
            continue
        quote = estimate_stay(row, req)
        if quote and quote['per_person_total_cny']+other_cost <= req['budget']:
            candidates.append((row, quote))
    if not candidates:
        return None
    row, quote = min(candidates, key=lambda pair: (pair[1]['per_person_total_cny'], pair[0]['id']))
    if row['id'] == accommodation.get('selected_hotel_id'):
        return None
    recommendation = recommendations[row['id']]
    plan = dict(accommodation.get('hotel_plan') or {})
    plan.update(selected_hotel_id=row['id'], stay_estimate=quote, hotel_name=row['name'],
        location=recommendation.get('location', ''), price_per_night=recommendation.get('price_per_night'),
        source=recommendation.get('source', row['source']),
        advantages=recommendation.get('advantages', []), disadvantages=recommendation.get('disadvantages', []),
        distance_to_attractions=recommendation.get('distance_to_attractions', {}),
        transport_accessibility=recommendation.get('transport_accessibility', '未知'))
    return {**accommodation, 'selected_hotel_id': row['id'], 'price_calculation': quote,
        'per_person_night_cny': quote['per_person_night_cny'], 'hotel_plan': plan,
        'area': recommendation.get('location') or req['destination'],
        'type': recommendation.get('lodging_tier', '未分类'),
        'reasons': recommendation.get('advantages') or accommodation.get('reasons', [])}
