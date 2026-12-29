"""根据已审核的各节点结果组装面向用户的旅行建议。"""
import re
from app.agents.services.travel_windows import minutes as _minute


_INTERNAL = re.compile(
    r'```|Traceback|\b\w*(?:Error|Exception)\b|'
    r'\b(?:Reviewer|Planner|Destination|Itinerary|Writer|Reflection)(?:执行失败|模型调用失败|模型调用超时)|'
    r'\b[A-Za-z_]+\w*\[\d+\](?:\.\w+)*|\b[a-z]+(?:_[a-z]+)+(?:\.[\w\[\].]+)?|'
    r'(?<![A-Za-z0-9])E?[A-Fa-f0-9]{24,}(?![A-Za-z0-9])|'
    r'\b[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}\b|'
    r'(?<![A-Za-z0-9])KI?\d+-\d+-v\d+(?![A-Za-z0-9])|取值字段|资料版本|导入版本|\b[A-Z]+(?:_[A-Z]+)+\b'
)


def public_text(value, fallback='相关信息暂时无法确认，请稍后重试。'):
    text = str(value or '').strip()
    if not text or _INTERNAL.search(text):
        return fallback
    for technical, label in (('pgvector', '景点资料库'), ('LangGraph', '规划服务'),
                             ('ReAct', '规划调整'), ('MCP', '查询服务')):
        text = text.replace(technical, label)
    return text


def travel_brief(state, days):
    """每天提供四条简明的决定，价格或时间缺失时保留未知。"""
    req = state['requirements']
    budget = state.get('budget_plan') or {}
    total = budget.get('estimated_total_cost')
    if total is None:
        total = sum(day.get('budgetTotal', (day['hotel']+day['food']+day['transport']+
                    day.get('other', 0)+sum(stop['cost'] for stop in day['stops']))*req['people']) for day in days)
    per_person = total/req['people']
    missing = any(row.get('amount') is None for row in budget.get('line_items', [])) or any(
        not stop.get('costKnown', True) for day in days for stop in day['stops'])
    money = lambda amount: f'¥{amount:,.2f}'
    names = list(dict.fromkeys(stop['name'] for day in days for stop in day['stops']))
    focus = '、'.join(names[:3]) + (f'等{len(names)}处景点' if len(names) > 3 else '')
    summary = public_text(f'以{focus}为主线，按当天开放时段、天气和交通衔接安排，保留用餐与休息。')
    budget_notice = (f'{req["people"]}人合计预估{money(total)}，人均{money(per_person)}；'
                     f'人均预算{money(req["budget"])}，'
                     + (f'超出{money(per_person-req["budget"])}。' if per_person > req['budget']
                        else f'剩余{money(req["budget"]-per_person)}。'))
    budget_notice += '未确认费用未计入，实际总额可能增加。' if missing else '参考价与估算以实际支付为准。'
    if not budget.get('line_items'):
        budget_notice += '缺少完整价格明细，请确认往返交通等费用是否包含。'
    details = {row['day']: row for row in state.get('itinerary', {}).get('detailed_days', [])}
    forecasts = {row['date']: row for row in state.get('weather_analysis', {}).get('days', [])}
    if not forecasts:
        forecasts = {row['date']: row for row in state.get('weather', {}).get('analysis', {}).get('days', [])}
    for index, day in enumerate(days, 1):
        activities = details.get(index, {}).get('activities', [])
        forecast = forecasts.get(day['date'], {})
        risks = forecast.get('risks', [])
        if risks:
            weather = '；'.join(list(dict.fromkeys(public_text(row.get('reason')) for row in risks))[:2])
            weather += ' 户外拍照和打卡可能受影响；室内外属性未确认的景点需先核实，遇恶劣天气暂停户外活动。'
        elif forecast.get('data_type') == 'forecast':
            weather = '当前预报未提示明显天气风险；打卡效果仍受能见度与临时天气影响，出发前复核。'
        else:
            weather = '当天预报尚未确认，暂不能判断户外打卡与拍照条件；出发前查预报，遇雨优先核实室内备选。'
        visits = [item for item in activities if item.get('activity_type') == 'attraction']
        margins, uncertain = [], False
        for left, right in zip(visits, visits[1:]):
            route = left.get('transport_to_next') or {}
            if not isinstance(route, dict):
                uncertain = True
                continue
            duration = route.get('estimated_minutes')
            if duration is None:
                uncertain = True
                continue
            start, end = _minute(left['end_time']), _minute(right['start_time'])
            occupied = sum(max(0, min(end, _minute(item['end_time']))-max(start, _minute(item['start_time'])))
                           for item in activities if item.get('activity_type') in ('meal', 'rest'))
            margins.append(end-start-occupied-duration)
            uncertain |= route.get('source') != 'verified_tool'
        if not margins:
            transport = '当天无景点间转场。住宿地往返与首末日交通仍需核实。' if len(day['stops']) <= 1 else '尚未取得完整逐段交通时间，不能保证衔接充裕；建议减少跨区转场。'
        elif min(margins) < 0:
            transport = '转场时间不足，请减少活动或调整顺序后出行。'
        elif min(margins) < 15:
            transport = f'扣除用餐、休息和交通后，最紧一段余量约{min(margins):g}分钟，衔接偏紧，建议减少一处活动。'
        else:
            transport = f'扣除用餐、休息和交通后，最紧一段仍余约{min(margins):g}分钟；候车和拥堵可能占用余量。'
        if uncertain:
            transport += '部分耗时为估算，出发前复核导航。'
        meal_rows = [row for row in state.get('food', {}).get('daily_meals', []) if row.get('day') == index]
        known = sum(row['estimated_cost_per_person'] for row in meal_rows if row.get('estimated_cost_per_person') is not None)
        food = f'建议三餐按当天游览区域就近选择，餐饮预算约{money(day["food"])} / 人。'
        if constraints := req.get('dietary_constraints'):
            food += public_text('忌口与过敏要求：'+'、'.join(constraints)+'；点餐前向商家确认。')
        if not meal_rows or any(not row.get('restaurant_name') for row in meal_rows):
            food += '部分餐厅待确认；优先满足忌口，避免专程绕路。'
        if any(row.get('estimated_cost_per_person') is None for row in meal_rows):
            food += f'已知餐费仅{money(known)} / 人，另有费用待核实。'
        daily_total = day.get('budgetTotal', (day['hotel']+day['food']+day['transport']+day.get('other', 0)+sum(stop['cost'] for stop in day['stops']))*req['people'])
        cost = f'当天约{money(daily_total/req["people"])} / 人，{req["people"]}人合计{money(daily_total)}。'
        if any(not stop.get('costKnown', True) for stop in day['stops']):
            cost += '未确认门票另计。'
        day['planningNotes'] = dict(weather=weather, transport=transport, food=food, budget=cost)
    return summary, budget_notice
