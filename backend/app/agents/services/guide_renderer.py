"""使用确定性逻辑组装已审核的旅行攻略，并保留证据来源。"""
from app.agents.services.ticket_evidence import ticket_price
from datetime import date, timedelta
from typing import Any
from app.agents.schemas.guide import FinalTravelGuide
from app.agents.services.presentation import public_text
from app.agents.services.itinerary_rules import planning_area


class GuideRenderer:
    """将已校验的 TravelState 转换为稳定的 JSON 结构。

    正文沿用已审核的内容，地点、价格、时间表及来源从对应节点的输出复制。
    """
    def assemble(self, state: dict[str, Any], legacy: dict[str, Any]) -> FinalTravelGuide:
        req = state['requirements']
        departure = date.fromisoformat(str(req['departure']))
        attractions = state.get('destination', {}).get('attractions', [])
        by_id = {str(row[key]): row for row in attractions for key in ('id', 'attraction_id') if row.get(key) is not None}
        selected_ids = {str(stop.get('attractionId')) for day in legacy.get('days', []) for stop in day.get('stops', [])}
        scheduled = [row for row in attractions if str(row.get('attraction_id') or row.get('id')) in selected_ids]
        all_attractions = [self._attraction(row) for row in scheduled]
        day_rows = []
        detailed_by_day = {int(row['day']): row for row in state.get('itinerary', {}).get('detailed_days', [])}
        budget_days = {int(row['day']): row for row in (legacy.get('budgetPlan') or {}).get('daily_costs', [])}
        food = state.get('food', {})
        meals_by_day: dict[int, list[dict]] = {}
        for meal in food.get('daily_meals', []):
            meals_by_day.setdefault(int(meal.get('day', 0)), []).append(meal)
        for day in legacy.get('days', []):
            day_no = int(day['id'].split('-')[-1]) if str(day.get('id', '')).startswith('day-') else int(day.get('day', 1))
            detailed = detailed_by_day.get(day_no, {})
            day_meals = meals_by_day.get(day_no, [])
            meals_by_time = {meal['time']: meal for meal in day_meals if meal.get('time')}
            timeline = []
            for item in detailed.get('activities', []):
                line = self._timeline(item, by_id)
                if item.get('activity_type') == 'meal' and (meal := meals_by_time.get(item['start_time'])):
                    line['title'] = meal.get('restaurant_name') or {
                        'breakfast': '早餐', 'lunch': '午餐', 'dinner': '晚餐'}[meal['meal_type']]
                    line['location'] = meal.get('location')
                    line['notes'] = meal.get('notes', [])
                    line['estimated_cost_per_person'] = meal.get('estimated_cost_per_person')
                    line['cost_status'] = {'verified_record': 'verified_reference',
                                          'budget_estimate': 'estimate'}.get(meal.get('cost_source'), 'unknown')
                timeline.append(line)
            if not timeline:
                timeline = [self._stop_timeline(stop) for stop in day.get('stops', [])]
            areas = []
            for item in timeline:
                if item['activity_type'] != 'attraction' or item.get('is_optional'):
                    continue
                place = by_id.get(str(item.get('attraction_id')), {})
                area = planning_area(place, req['destination'])
                if area and (label := public_text(area.label, '')) and label not in areas:
                    areas.append(label)
            daily_cost = round(float(day.get('hotel') or 0) + float(day.get('food') or 0) +
                               float(day.get('transport') or 0) +
                               sum(float(stop.get('cost') or 0) for stop in day.get('stops', [])), 2)
            # 每日金额包含预算中的机动金和其他费用，保留账本的实际每日分摊。
            authoritative = budget_days.get(day_no)
            daily_group = round(daily_cost*req['people'], 2)
            if authoritative is not None:
                daily_cost = authoritative['per_person_cost']
                daily_group = authoritative['estimated_total_cost']
            date_value = date.fromisoformat(day.get('date') or (departure+timedelta(days=day_no-1)).isoformat())
            day_rows.append({
                'day': day_no, 'date': date_value, 'title': day.get('title') or f'第{day_no}天', 'area_labels': areas,
                'timeline': timeline, 'meals': self._daily_meals(day_meals),
                'expected_cost_per_person': daily_cost,
                'expected_cost_total': daily_group,
                'weather': self._weather(day, state, date_value),
                'cost_notice': '每日费用直接取自预算核算（包含其他费用和机动预留）；未知票价仍需核实。' if authoritative
                    else '旧数据缺少逐日权威预算；按已知分类汇总，可能不含其他费用，请参考总预算明细。',
            })
        route = [
            f"第{day['day']}天·{'、'.join(day['area_labels']) or '片区名称待核实'}：" + (' → '.join(
                ' '.join(public_text(item['title'], '景点名称待核实').split())
                for item in day['timeline'] if item['activity_type'] == 'attraction' and not item.get('is_optional')
            ) or '休息与自由安排')
            for day in day_rows
        ]
        sources = legacy.get('knowledgeSources', [])
        rail = state.get('rail_plan') or legacy.get('railPlan') or state.get('transport', {}).get('rail_plan', {})
        # 将审核建议保存在审核记录中，避免把建议中的新地点当作已核验的出行提示。
        tips = []
        tips.extend(dict(text=value, source_type='agent_result') for value in legacy.get('tips', []))
        packing = self._packing_list(state)
        backups = self._backup_options(attractions, selected_ids)
        if not backups:
            backups = [{'name': '未提供已检索且未纳入主行程的备选景点', 'status': 'unavailable',
                        'notice': '目的地资料中没有可作为备选的未排景点；未生成虚构替代方案。'}]
        accommodation = state.get('accommodation', {})
        recommendations = accommodation.get('recommendations') or accommodation.get('hotel_recommendations') or []
        hotel_rows = [self._hotel(row) for row in recommendations]
        if not hotel_rows and accommodation.get('hotel_name'):
            hotel_rows = [self._hotel(accommodation)]
        if not hotel_rows:
            hotel_rows = [dict(hotel_name=None, location=None, price_per_night=None, price_basis='unknown',
                               source='unknown', notice='未提供住宿推荐或价格；房态和可预订性未知。')]
        unknown = self._unknown_fields(scheduled, state, day_rows, rail, hotel_rows)
        return FinalTravelGuide.model_validate({
            'title': legacy['title'], 'summary': legacy['summary'], 'article': legacy.get('article', ''),
            'recommendation': legacy.get('recommendation', {}),
            'media': legacy.get('media', {}),
            'basic_info': {
                'destination': req['destination'], 'departure_date': departure,
                'return_date': departure+timedelta(days=req['days']-1),
                'travel_days': req['days'], 'traveler_count': req['people'],
                'departure_city': req.get('origin') or None,
                'per_person_budget': req['budget'], 'total_budget': req['budget']*req['people'],
            },
            'route_overview': route, 'attractions': all_attractions,
            'daily_itinerary': day_rows,
            'transport_plan': legacy.get('transportPlan', {}),
            'rail_plan': rail,
            'accommodations': hotel_rows,
            'food_recommendations': {'status': food.get('status', 'unavailable'),
                'preferences': food.get('cuisine_preferences', []),
                'dietary_constraints': food.get('dietary_constraints') or req.get('dietary_constraints', []),
                'restaurants': food.get('restaurants', []), 'daily_meals': food.get('daily_meals', []),
                'data_notice': food.get('data_notice') or '未提供已核实的餐厅信息；营业状态未知。'},
            'budget_breakdown': legacy.get('budgetPlan', {}),
            'travel_tips': tips[:30], 'packing_checklist': packing,
            'backup_options': backups,
            'critic_assessment': legacy.get('review', {}), 'sources': sources,
            'weather_analysis': state.get('weather_analysis', {}),
            'event_monitor': state.get('event_monitor', {}),
            'unknown_information': unknown,
            'warnings': legacy.get('warnings', []),
            'degraded': legacy.get('degraded', []),
        })

    @staticmethod
    def _attraction(row: dict) -> dict:
        point = row.get('location')
        if not isinstance(point, (tuple, list)):
            point = [row.get('longitude'), row.get('latitude')]
        if len(point) != 2:
            point = [None, None]
        source_ids = row.get('citation_ids') or []
        amount, status = ticket_price(row)
        return {
            'attraction_id': str(row.get('attraction_id') or row.get('id') or ''),
            'name': row.get('name') or '名称未知', 'category': row.get('category'),
            'description': row.get('description') or None, 'address': row.get('address') or None,
            'longitude': point[0], 'latitude': point[1],
            'coordinate_source': 'amap_mcp' if row.get('location_source') == 'amap_mcp' else 'pgvector' if all(x is not None for x in point) else 'unknown',
            'ticket_price_per_person': amount,
            'ticket_price_status': status,
            'opening_hours': row.get('opening_hours') or None,
            'opening_hours_status': 'verified_record' if row.get('opening_hours') else 'unknown',
            'recommended_duration_minutes': row.get('duration_minutes'), 'citations': source_ids,
            'image_url': row.get('image_url') or None,
            'image_source': (row.get('image_source') or '待核实') if row.get('image_url') else 'CityArtwork',
            'image_kind': row.get('image_kind') or ('source_photo' if row.get('image_url') else 'illustration'),
            'source_url': row.get('source_url') or None,
        }

    @staticmethod
    def _timeline(item: dict, attractions: dict[str, dict]) -> dict:
        ident = item.get('attraction_id')
        attraction = attractions.get(str(ident), {})
        cost = item.get('estimated_cost')
        cost_source = item.get('estimated_cost_source', 'unknown')
        if item.get('activity_type') == 'attraction':
            cost, cost_source = ticket_price(attraction)
        elif cost_source == 'unknown':
            cost = None
        return {
            'attraction_id': str(attraction.get('attraction_id') or ident) if ident is not None else None,
            'is_optional': item.get('is_optional', False),
            'start_time': item.get('start_time'), 'end_time': item.get('end_time'),
            'title': item.get('activity_name') or '活动名称未知',
            'activity_type': item.get('activity_type', 'activity'),
            'location': item.get('location') or attraction.get('address'),
            'duration_minutes': item.get('estimated_duration'),
            'estimated_cost_per_person': cost,
            'cost_status': cost_source,
            'transport_to_next': GuideRenderer._transfer(item.get('transport_to_next')),
            'notes': [item['notes']] if item.get('notes') else [],
            'citations': attraction.get('citation_ids', []),
        }

    @staticmethod
    def _transfer(route) -> str | None:
        if isinstance(route, str):
            return public_text(route, '') or None
        if not isinstance(route, dict):
            return None
        mode = public_text(route.get('mode'), '方式待核实')
        minutes = route.get('estimated_minutes')
        if minutes is None:
            return f'{mode}，耗时待核实'
        qualifier = '查询约' if route.get('source') == 'verified_tool' else '按行程估算约'
        return f'{mode}，{qualifier}{minutes}分钟'

    @staticmethod
    def _stop_timeline(stop: dict) -> dict:
        ident = stop.get('attractionId')
        amount, status = ticket_price(stop)
        return {'attraction_id': str(ident) if ident is not None else None,
                'is_optional': stop.get('isOptional', False),
                'start_time': stop.get('time'), 'title': stop.get('name', '活动名称未知'),
                'activity_type': 'attraction', 'location': stop.get('address'),
                'duration_minutes': stop.get('duration'), 'estimated_cost_per_person': amount,
                'cost_status': status,
                'notes': [], 'citations': stop.get('citation_ids', [])}

    @staticmethod
    def _meal(row: dict) -> dict:
        return {'meal_type': row.get('meal_type', '餐次未知'), 'restaurant_name': row.get('restaurant_name'),
                'food_type': row.get('food_type'), 'dishes': row.get('signature_dishes', []),
                'average_cost_per_person': row.get('estimated_cost_per_person'),
                'location': row.get('location'), 'source': row.get('source', 'unknown'),
                'notice': row.get('recommended_reason') or '餐厅当前营业状态：未知',
                'query_status': row.get('query_status', 'unknown'),
                'cost_status': row.get('cost_source', 'unknown'), 'fetched_at': row.get('fetched_at')}

    @classmethod
    def _daily_meals(cls, rows: list[dict]) -> list[dict]:
        by_type = {row.get('meal_type'): row for row in rows}
        return [cls._meal(by_type[meal]) if meal in by_type else {
            'meal_type': meal, 'restaurant_name': None, 'food_type': None, 'dishes': [],
            'average_cost_per_person': None, 'location': None, 'source': 'unknown',
            'notice': '未提供该餐次的可核实餐厅推荐。'}
            for meal in ('breakfast', 'lunch', 'dinner')]

    @staticmethod
    def _weather(day, state, stamp):
        forecast = (state.get('weather', {}).get('days') or {}).get(stamp.isoformat()) or day.get('weather') or {}
        source = forecast.get('source')
        if not source and forecast.get('low') is not None and forecast.get('high') is not None:
            source = state.get('weather', {}).get('source')
        if source == '天气预报 MCP':
            source = 'weather_mcp'
        return dict(forecast, source=source or 'unknown') if forecast else {
            'status': 'unknown', 'source': 'unknown', 'notice': '未提供天气信息'}

    @staticmethod
    def _hotel(row: dict) -> dict:
        rate = row.get('price_per_night')
        source = row.get('source', 'unknown')
        if source == 'meituan_hotel':
            source = 'meituan_hotel_mcp'
        return {'hotel_name': row.get('hotel_name') or None, 'location': row.get('location') or None,
                'price_per_night': rate,
                'price_basis': 'per_room_reference' if rate is not None or (source == 'meituan_hotel_mcp'
                                and row.get('package_price') is not None) else 'unknown',
                'package_price': row.get('package_price'), 'package_nights': row.get('package_nights'),
                'source': source, 'advantages': row.get('advantages', []),
                'disadvantages': row.get('disadvantages', []),
                'notice': '价格为每房参考价。房态与可预订性未确认。'}

    @staticmethod
    def _unknown_fields(attractions: list[dict], state: dict, days, rail, hotels) -> list[str]:
        unknown = list(state.get('unknown_information') or [])
        for row in attractions:
            name = row.get('name') or '景点名称未知'
            if not row.get('description'):
                unknown.append(f'{name}：暂无可引用的景点简介')
            if not row.get('opening_hours'):
                unknown.append(f'{name}：开放时间未知')
            if ticket_price(row)[1] == 'unknown':
                unknown.append(f'{name}：门票价格未知')
            point = row.get('location')
            if not isinstance(point, (tuple, list)):
                point = [row.get('longitude'), row.get('latitude')]
            if not point or len(point) < 2 or point[0] is None or point[1] is None:
                unknown.append(f'{name}：经纬度未知')
            if not row.get('image_url'):
                unknown.append(f'{name}：实景图片待核实')
        if state.get('weather', {}).get('status') != 'available':
            unknown.append('天气：未获得可用预报')
        missing_dates = [row['date'].isoformat() for row in days if row['weather']['source'] == 'unknown']
        if missing_dates:
            unknown.append('天气：'+ '、'.join(missing_dates)+'预报待核实')
        if (not state.get('accommodation', {}).get('recommendations')
                and not state.get('accommodation', {}).get('hotel_recommendations')
                and not state.get('accommodation', {}).get('hotel_name')):
            unknown.append('住宿：未提供已核实推荐')
        req = state['requirements']
        origin = req.get('origin') or ''
        gaps = []
        if req['days'] > 1 and not any(row['source'] == 'meituan_hotel_mcp' and
                (row['price_per_night'] is not None or row.get('package_price') is not None) for row in hotels):
            gaps.append('住宿：美团酒店参考价待核实')
        if origin and origin.removesuffix('市') != req['destination'].removesuffix('市'):
            options = rail.get('options') or []
            if not options:
                gaps.append('12306：出发日期的车次及参考票价待核实')
            elif not any(row.get('prices') for row in options):
                gaps.append('12306：参考票价待核实')
        return list(dict.fromkeys(gaps + unknown))[:50]

    @staticmethod
    def _packing_list(state: dict) -> list[dict]:
        weather = state.get('weather', {})
        if weather.get('status') != 'available':
            return [{'text': '未取得天气资料；请依据出发前天气预报自行准备衣物和雨具。', 'source_type': 'unknown'}]
        return [{'text': '根据已取得的天气信息准备相应衣物；具体天气以出发前更新为准。',
                 'source_type': 'agent_result'}]

    @staticmethod
    def _backup_options(attractions: list[dict], selected: set[str]) -> list[dict]:
        options = []
        for row in attractions:
            ident = str(row.get('id') or row.get('attraction_id') or '')
            aliases = {ident, str(row.get('attraction_id') or ident)}
            if ident and aliases.isdisjoint(selected) and row.get('citation_ids'):
                options.append({'name': row.get('name') or '景点名称未知',
                    'category': row.get('category'), 'description': row.get('description'),
                    'citations': row.get('citation_ids', []),
                    'status': 'researched_candidate_not_scheduled',
                    'notice': '来自已研究景点候选，不属于审核通过的主行程；使用前核实开放时间与交通。'})
        return options[:2]
