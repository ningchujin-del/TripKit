"""通过确定性程序计算预算，省去模型调用。"""
from app.agents.services.budget_calculation import BudgetCalculation, BudgetCalculationInput
from app.agents.contract import AgentExecutionError
from app.agents.provider import AgentError
from app.agents.schemas.budget import BudgetPlanResult
from app.agents.schemas.travel_requirements import RequirementExtraction
from app.agents.tools.tool_registry import LocalTool


LEDGER = LocalTool('budget.calculate', BudgetCalculationInput, BudgetPlanResult, BudgetCalculation.calculate)


async def budget(state, runtime):
    req = state['requirements']
    try:
        requirements = RequirementExtraction(
            destination=req['destination'], departure_city=req.get('origin') or None,
            travel_date=req['departure'], travel_days=req['days'], traveler_count=req['people'],
            total_budget=req['budget']*req['people'], per_person_budget=req['budget'],
            interests=req.get('interests', []), travel_style=req.get('pace'),
            food_preference=req.get('food_preference', []),
            dietary_constraints=req.get('dietary_constraints', []),
            accommodation_preference=req.get('accommodation_preference') or '',
            special_requirements=[req.get('notes', '')] if req.get('notes') else [],
        )
        payload = BudgetCalculationInput.model_validate({
            'travel_requirements': requirements,
            'itinerary': {
                **state.get('itinerary', {}),
                'candidate_attractions': state.get('destination', {}).get('attractions', []),
            },
            'accommodation': state.get('accommodation', {}),
            'food': state.get('food', {}),
            'transport_plan': state.get('transport_plan', {}),
            'transport_fallback': state.get('transport', {}),
            'knowledge_sources': state.get('knowledge', {}).get('sources', []),
            'budget_revision': state.get('revision', 0),
        })
        registry = getattr(runtime, 'tools', None)
        plan = registry.invoke_local('budget', LEDGER.name, payload) if registry else LEDGER.invoke(payload)
        if plan.is_over_budget and getattr(runtime, 'model', None):
            plan = await BudgetCalculation(runtime.model).advise(plan, payload)
        else:
            plan.optimization_suggestions = BudgetCalculation._deterministic_suggestions(plan, payload)
            plan.advice_status = 'fallback'
            plan.advice_notice = '预算金额与建议由程序根据费用明细生成。'
    except AgentExecutionError as exc:
        raise AgentError(str(exc), code=exc.code, retry_exhausted=exc.retry_exhausted) from exc
    except Exception as exc:
        raise AgentError('程序预算计算失败，未输出未校验金额',
                         code=getattr(exc, 'code', None) or 'budget_calculation_failed') from exc

    days = req['days']
    nights = max(0, days-1)
    legacy = {
        # 为兼容现有渲染器，以下金额继续按人计价。
        'hotel_per_night': round(plan.hotel_cost.per_person/max(1, nights), 2) if nights else 0.,
        'food_per_day': round(plan.food_cost.per_person/max(1, days), 2) if days else 0.,
        'transport_per_day': round(plan.transport_cost.per_person/max(1, days), 2) if days else 0.,
        'adjustments': plan.optimization_suggestions[:10],
        'assumptions': plan.calculation_notes[:10] or ['费用根据当前可用资料核算，未核实项目仍需出行前确认。'],
        'calculation': plan.model_dump(mode='json'),
    }
    hotel_quote = state.get('accommodation', {}).get('price_calculation')
    if hotel_quote:
        legacy['hotel_stay'] = hotel_quote
        legacy['hotel_per_night'] = hotel_quote['per_person_night_cny']
    legacy['assumptions'] = [*legacy['assumptions'], '预算金额由程序根据已取得的住宿、餐饮、交通和门票数据计算；未知项未按零成本计入。'][:10]
    return {'budget': legacy, 'budget_plan': plan.model_dump(mode='json')}
