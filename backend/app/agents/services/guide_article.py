import re
from app.agents.services.presentation import public_text
from app.agents.services.ticket_evidence import ticket_label
from app.core.agent_policy import route_policy


def guide_recommendation(plan):
    req, days = plan['requirements'], plan['days']
    people = req['people']
    ledger = plan.get('budgetPlan') or {}
    stale = ledger.get('provenance_stale', False)
    safe = lambda value: public_text(value, '')
    money = lambda value: '¥'+f'{float(value):,.2f}'.rstrip('0').rstrip('.')
    daily_budget = {row['day']: row for row in ledger.get('daily_costs', [])} if not stale else {}
    weather_days = {row['date']: row for row in plan.get('weatherAnalysis', {}).get('days', [])} if not stale else {}
    def day_cost(index, day):
        authoritative = daily_budget.get(index, {})
        if authoritative.get('estimated_total_cost') is not None:
            return authoritative['estimated_total_cost']
        return day.get('budgetTotal', (day['hotel']+day['food']+day['transport']+day.get('other', 0)
                       +sum(stop['cost'] for stop in day['stops']))*people)
    total = ledger.get('estimated_total_cost') if not stale else None
    if total is None:
        total = sum(day_cost(index, day) for index, day in enumerate(days, 1))
    per_person = ledger.get('per_person_cost') if not stale else None
    if per_person is None:
        per_person = total/people
    origin = safe(req.get('origin'))
    interests = [safe(value) for value in req.get('interests', []) if safe(value)][:2]
    overview = ' · '.join([f'{safe(req["destination"])}{req["days"]}日游', f'{people}人',
        *(['从'+origin+'出发'] if origin else []), *interests])
    rows = []
    for index, day in enumerate(days, 1):
        stops = day['stops']
        weather = day.get('weather') or {}
        label = safe(weather.get('label'))
        if weather.get('low') is not None and weather.get('high') is not None:
            weather_text = f'{label} {weather["low"]:g}–{weather["high"]:g}℃'
            weather_alerts = {'thunderstorm': '雷暴，避免暴露户外活动', 'rain': '降雨可能影响户外活动',
                              'heat': '高温，减少户外暴露', 'wind': '大风，避开临水高处',
                              'cold': '低温，注意保暖防滑'}
            for risk in weather_days.get(day['date'], {}).get('risks', []):
                if risk.get('code') in weather_alerts:
                    weather_text += ' · '+weather_alerts[risk['code']]
        else:
            weather_text = '预报待更新，户外安排待确认'
        note = safe((day.get('planningNotes') or {}).get('transport')) if not stale else ''
        margin = re.search(r'(?:余量约|仍余约)([\d.]+)分钟', note)
        if '不足' in note:
            transport = '转场时间不足，需调整'
        elif margin:
            transport = '最紧转场余约'+margin[1]+'分钟'+('（含估算）' if '估算' in note else '')
            if float(margin[1]) < route_policy.get().transfer_buffer_minutes:
                transport += ' · 衔接偏紧'
        elif len(stops) <= 1:
            transport = '无景点间转场'
        else:
            transport = '转场耗时待核实，预留候车时间'
        restaurants = list(dict.fromkeys(safe(meal.get('restaurant_name'))
            for meal in plan.get('foodAdvice', {}).get('daily_meals', [])
            if meal.get('day') == index and safe(meal.get('restaurant_name')))) if not stale else []
        food_cost = daily_budget.get(index, {}).get('food_cost') or {}
        food = '、'.join(restaurants) if restaurants else '餐厅待确认'
        if food_cost.get('source') not in (None, 'unknown'):
            food += f' · 已计约{money(food_cost["per_person"])} / 人'
        description = next((safe(stop.get('description')) for stop in stops
            if safe(stop.get('description')) not in ('', '暂无景点简介', '景点简介暂无已验证资料。')), '')
        highlight = re.split(r'[。；;\n]', description)[0]
        if len(highlight) > 32:
            highlight = highlight[:31]+'…'
        group_cost = day_cost(index, day)
        person_cost = daily_budget.get(index, {}).get('per_person_cost', group_cost/people)
        rows.append(dict(day=index, route=[safe(stop['name']) for stop in stops] or ['休息与自由安排'],
            highlight=highlight, weather=weather_text, transport=transport, food=food,
            cost=f'{money(person_cost)} / 人（参考价）', total=f'{people}人合计{money(group_cost)}（参考价）'))
    hotel = plan.get('accommodation') or {}
    quote = hotel.get('price_calculation') if not stale else None
    if req['days'] <= 1:
        lodging = '单日行程，无需过夜住宿'
    elif quote and quote.get('hotel_name'):
        lodging = f'{safe(quote["hotel_name"])} · {quote["rooms"]}间 / {quote["nights"]}晚 · 合计{money(quote["group_total_cny"])}（参考价）'
        if quote.get('paid_nights_per_room', 0) > quote['nights']:
            lodging += f' · 套餐计费{quote["paid_nights_per_room"]}晚'
    else:
        lodging = (safe(hotel.get('area')) or '住宿区域待定')+f' · 预留{money(sum(day["hotel"] for day in days))} / 人（参考价） · 酒店待确认'
    amounts = dict(ticket=sum(stop['cost'] for day in days for stop in day['stops']),
        hotel=sum(day['hotel'] for day in days), food=sum(day['food'] for day in days),
        transport=sum(day['transport'] for day in days), other=sum(day.get('other', 0) for day in days))
    if ledger.get('line_items') and not stale:
        amounts = {key: sum(row.get('amount') or 0 for row in ledger['line_items']
            if row['category'] == key and row.get('included_in_total'))/people for key in amounts}
    if not stale:
        for key in amounts:
            category = (ledger.get(key+'_cost') or {}).get('per_person')
            if category is not None:
                amounts[key] = category
    labels = dict(ticket='门票', hotel='住宿', food='餐饮', transport='交通', other='预留')
    unknown_tickets = any(stop.get('costKnown') is False for day in days for stop in day['stops'])
    breakdown = ' · '.join(labels[key]+' '+('待核实' if key == 'ticket' and not value and unknown_tickets else money(value))
                           for key, value in amounts.items())
    tips = []
    if constraints := [safe(value) for value in req.get('dietary_constraints', []) if safe(value)]:
        tips.append('忌口：'+'、'.join(constraints)+'，点餐前确认食材')
    unknown = [safe(stop['name']) for day in days for stop in day['stops'] if stop.get('costKnown') is False]
    if unknown:
        tips.append('门票价格待确认（另计）：'+'、'.join(unknown[:2])+(f'等{len(unknown)}处' if len(unknown) > 2 else ''))
    confirm = []
    if any(not stop.get('opening_hours') for day in days for stop in day['stops']):
        confirm.append('预约与开放时间')
    if req['days'] > 1:
        confirm.append('酒店房态及额外收费')
    if origin and origin.removesuffix('市') != req['destination'].removesuffix('市'):
        confirm.append('往返车次与票价')
    if plan.get('review', {}).get('semantic_review_status') == 'unavailable':
        confirm.append('完整行程需复核')
    if confirm:
        tips.append('待确认：'+'、'.join(confirm)+'；未知费用另计')
    budget = f'人均约{money(per_person)} · {people}人合计约{money(total)}（参考价） · 预算{money(req["budget"])} / 人'
    return dict(overview=overview, days=rows, lodging=lodging, budget=budget, breakdown=breakdown, tips=tips)


def guide_article(plan):
    result = guide_recommendation(plan)
    def cell(value):
        return str(value).replace('|', '｜').replace('\n', ' ')

    lines = [result['overview'], '', '### 行程速览', '| 日期 | 主要安排 | 人均花费 |', '| --- | --- | --- |']
    for day in result['days']:
        route = ' → '.join(day['route'][:3])
        if len(day['route']) > 3:
            route += f'等{len(day["route"])}处'
        if len(route) > 100:
            route = route[:99]+'…'
        lines.append(f'| 第{day["day"]}天 | {cell(route)} | {cell(day["cost"])} |')
    lines.extend(['', '预算：'+result['budget'], '分项参考价：'+result['breakdown'], '住宿：'+result['lodging']])
    req = plan['requirements']
    origin = public_text(req.get('origin'), '')
    if origin and origin.removesuffix('市') != req['destination'].removesuffix('市'):
        options = (plan.get('railPlan') or {}).get('options') or []
        train = options[0] if options and not (plan.get('budgetPlan') or {}).get('provenance_stale') else None
        if train:
            journey = (f'{public_text(train["train_code"])} {public_text(train.get("origin"), "出发站待核实")} '
                       f'{train["departure_time"]} → {public_text(train.get("destination"), "到达站待核实")} {train["arrival_time"]}')
            prices = train.get('prices') or []
            price = next((row for row in prices if row['seat_name'] == '二等座'), prices[0] if prices else None)
            if price:
                journey += f' · {public_text(price["seat_name"])}参考价 ¥{price["price_cny"]:g} / 人（未计入）'
            else:
                journey += ' · 参考票价待核实'
        else:
            journey = '首末日预留往返时间，车次与票价待确认'
        label = '去程' if train else '往返'
        lines.append(f'{label}：{origin} → {public_text(req["destination"])} · {journey}')
    for day in result['days']:
        lines.extend(['', f'### 第{day["day"]}天 · 人均 '+day['cost']])
        if day['highlight'] and not day['highlight'].startswith('地图地点资料'):
            lines.append('亮点：'+day['highlight'])
        lines.extend(['天气：'+day['weather'], '交通：'+day['transport'], '用餐：'+day['food']])
    lines.append('')
    lines.extend('• '+tip for tip in result['tips'])
    return '\n'.join(lines)


_MARKDOWN_CHARS = str.maketrans('|[]*<>' + chr(96) + chr(92), '｜［］＊＜＞｀＼')


def _short(text, limit):
    return text if len(text) <= limit else text[:limit-1].rstrip() + '…'


def _price(value, missing='待核实'):
    return missing if value is None else '¥' + f'{value:,.2f}'.rstrip('0').rstrip('.')


def _scenic_excerpt(scene, sources, text, limit):
    description = re.split(r'[。！？；]', text(scene.get('description')), maxsplit=1)[0]
    if not description or description in ('暂无景点简介', '景点简介暂无已验证资料') or description.startswith('地图地点资料'):
        return ''
    social = any('douyin.com/' in str(sources.get(citation, {}).get('url') or '')
                 for citation in scene['citations'])
    return ('抖音摘录 · ' if social else '') + _short(description, limit)


def _compact_day_story(day, scenes, text):
    parts = []
    attractions = [item for item in day['timeline']
                   if item['activity_type'] == 'attraction' and not item.get('is_optional')]
    if not attractions:
        return '当天休息与自由安排，具体活动待核实。'
    for index, item in enumerate(attractions):
        scene = scenes.get(item.get('attraction_id'), {})
        name = text(item.get('title'), '景点名称待核实', 28)
        setting = _scenic_excerpt(scene, {}, text, 34) or '景点特色待核实'
        price = scene.get('ticket_price_per_person')
        practical = '门票 '+ticket_label(price, scene.get('ticket_price_status', 'unknown'))
        duration = item.get('duration_minutes') or scene.get('recommended_duration_minutes')
        practical += ' · 建议停留 '+(f'{duration} 分钟' if duration else '时长待核实')
        if index < len(attractions)-1:
            practical += ' · 转场 '+text(item.get('transport_to_next'), '方式与耗时待核实', 28)
        time = ' '.join(filter(None, (text(item.get('start_time'), limit=5), name)))
        sentence = f'{time}：{setting}。{practical}。'
        if sum(map(len, parts)) + len(sentence) > 300:
            break
        parts.append(sentence)
    return ''.join(parts) or '当日安排信息较多，请查看下方行程卡片。'


def writer_content(guide, *, selected_hotel=None):
    sources = {str(row['citation']): row for row in guide['sources'] if row.get('citation')}
    citations = set(sources)
    for scene in guide['attractions']:
        citations.update(scene['citations'])
    for day in guide['daily_itinerary']:
        for item in day['timeline']:
            citations.update(item['citations'])
    pattern = '|'.join(re.escape(value) for value in sorted(citations - {''}, key=len, reverse=True))
    references = re.compile(r'(?<![A-Za-z0-9])(?:' + pattern + r')(?![A-Za-z0-9])') if pattern else None

    def text(value, fallback='', limit=100):
        value = public_text(value, '')
        if references:
            value = references.sub('', value)
        value = re.sub(r'https?://\S+', '', value)
        value = ' '.join(value.split()).strip(' ·：')
        return _short(value or fallback, limit).translate(_MARKDOWN_CHARS)

    info = guide['basic_info']
    origin = text(info['departure_city'], limit=9)
    destination = text(info['destination'], '目的地', 10)
    base_title = (origin + '→' if origin else '') + f'{destination}{info["travel_days"]}日'
    days = guide['daily_itinerary']
    stops = [item for day in days for item in day['timeline']
             if item['activity_type'] == 'attraction' and not item.get('is_optional')]
    names = list(dict.fromkeys(name for item in stops if (name := text(item['title'], limit=36))))
    title = base_title
    if names:
        space = max(0, 30 - len(base_title) - 1)
        if len(names) == 1 and space:
            title += '：' + _short(names[0], space)
        elif space >= 3:
            left = min(len(names[0]), (space-1)//2)
            right = min(len(names[1]), space-1-left)
            title += '：' + _short(names[0], space-1-right) + '与' + _short(names[1], right)
    title = _short(title, 30)

    ledger = guide['budget_breakdown']
    if ledger.get('provenance_stale'):
        ledger = {}
    person, total = ledger.get('per_person_cost'), ledger.get('estimated_total_cost')
    budget = f'人均参考价 {_price(person)}' if person is not None else '人均参考花费待核实'
    if total is not None:
        budget += f'，{info["traveler_count"]}人合计参考价 {_price(total)}'
    start = f'{base_title}，{info["traveler_count"]}人同行'
    route = ' → '.join(_short(name, 16) for name in names[:3])
    lead = start + (f'，以{route}为主线。' if route else '，行程以已审核安排为准。')
    scenes = {row['attraction_id']: row for row in guide['attractions']}
    highlight = ''
    for item in stops[:3]:
        excerpt = _scenic_excerpt(scenes.get(item.get('attraction_id'), {}), sources, text, 28)
        if excerpt:
            highlight = f'{text(item["title"], limit=18)} · {excerpt}。'
            break
    summary = f'{lead}{highlight}{budget}。'
    if any(not row.get('included_in_total') for row in ledger.get('line_items', [])):
        summary += '待核实费用另计。'

    sections = [_short(lead, 80)]
    sections.extend(f'第{day["day"]}天 · {day["date"][5:]}\n{_compact_day_story(day, scenes, text)}'
                    for day in days)
    sections.append('出发前复核开放时间、天气与交通安排。')
    return {'title': title, 'summary': _short(lead, 80), 'article': '\n\n'.join(sections)}
