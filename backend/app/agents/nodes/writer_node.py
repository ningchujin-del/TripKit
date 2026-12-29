import asyncio
from app.agents.services.guide_renderer import GuideRenderer
from app.agents.provider import AgentError
from .shared import make_final, build_days
from app.agents.services.presentation import travel_brief
from app.agents.services.guide_article import guide_recommendation, writer_content
from app.agents.services.ticket_evidence import ticket_label, ticket_price
from app.agents.schemas.guide import FinalTravelGuide, GuideGeneratorInput
from app.agents.tools.tool_registry import LocalTool


RENDER_GUIDE = LocalTool('guide.render', GuideGeneratorInput, FinalTravelGuide,
                       lambda data: GuideRenderer().assemble(data.travel_state, data.audited_guide))


def require_passing_review(state):
    review = state.get('review') or {}
    errors = [row for row in review.get('issues', []) if row['severity'] == 'error']
    if not review.get('passed') or errors:
        raise AgentError('行程仍有未解决的问题，暂不能生成攻略', stage='reviewer',
                         code='review_constraints', issues=errors)


async def writer(state, runtime):
    require_passing_review(state)
    approved_days = build_days(state)
    used = list(dict.fromkeys(c for day in approved_days for stop in day['stops'] for c in stop.get('citation_ids', [])))
    req = state['requirements']
    provisional_summary, budget_notice = travel_brief(state, approved_days)
    writing = dict(title=f'{req["destination"]}{req["days"]}日游', summary=provisional_summary,
        tips=[budget_notice, '出发前复核天气、营业时间、交通与餐厅；遇恶劣天气优先调整户外活动。'],
        cited_source_ids=used)
    final = make_final(state, writing)
    final['days'] = approved_days
    final['budgetNotice'] = budget_notice
    final['recommendation'] = guide_recommendation(final)
    if getattr(runtime, 'enrich_guide_media', None):
        try:
            # 为最终交付和保存留出时间，限制可选图片的查询耗时。
            from app.agents.services.model_adapter import deadline_remaining
            remaining = deadline_remaining()
            if remaining is None:
                remaining = getattr(runtime, 'remaining', lambda: None)()
            budget = 8 if remaining is None else min(8, max(0, remaining-10))
            if budget <= 0:
                raise TimeoutError('No remaining budget for optional guide photos')
            async with asyncio.timeout(budget):
                final['media'] = await runtime.enrich_guide_media(final)
        except Exception:
            # 可选图片来源失败时使用城市配图，行程按自身的证据状态处理。
            final['media'] = {}
    try:
        payload = {
            'travel_state': _guide_state_view(state), 'audited_guide': final,
        }
        registry = getattr(runtime, 'tools', None)
        rendered = registry.invoke_local('writer', RENDER_GUIDE.name, payload) if registry else RENDER_GUIDE.invoke(payload)
        guide = rendered.model_dump(mode='json')
        hotel_quote = final['accommodation'].get('price_calculation') or {}
        content = writer_content(guide, selected_hotel=hotel_quote.get('hotel_name'))
    except Exception:
        content = _template_content(final)
        final['degraded'] = list(dict.fromkeys([*final.get('degraded', []), '攻略文字生成暂不可用，已使用结构化行程拼接基础版']))
        final['warnings'] = list(dict.fromkeys([*final.get('warnings', []), *final['degraded']]))
        final['quality'] = 'degraded'
        guide = {'title': final['title'], 'summary': content['summary'], 'article': content['article'],
            'degraded': final['degraded']}
    guide.update(content)
    final.update(content, articleGenerated=True)
    final['guide'] = guide
    return {'final': final, 'final_guide': guide, 'execution_status': 'completed'}


def _guide_state_view(state):
    """只传入确定性攻略组装所需的字段。"""
    keys = ('requirements', 'destination', 'itinerary', 'food', 'rail_plan', 'transport',
            'accommodation', 'weather_analysis', 'event_monitor', 'weather', 'unknown_information')
    return {key: state[key] for key in keys if key in state}


def _template_content(final):
    """仅使用已校验的字段生成最后的兜底正文。"""
    req = final['requirements']
    lead = f"{req.get('destination', '目的地待核实')}{req.get('days', 1)}日游 · {req.get('people', 1)}人"
    lines = [lead[:80]]
    for index, day in enumerate(final.get('days', []), 1):
        parts = []
        for stop in day.get('stops', []):
            description = ' '.join((stop.get('description') or '').split())
            scene = description.split('。', 1)[0][:38] or '景点特色待核实'
            ticket = ticket_label(*ticket_price(stop))
            duration = f"{stop['duration']} 分钟" if stop.get('duration') else '时长待核实'
            part = f"{stop.get('time', '时段待核实')} {stop.get('name', '景点名称待核实')}：{scene}。门票 {ticket}，建议停留 {duration}。"
            if sum(map(len, parts)) + len(part) > 300:
                break
            parts.append(part)
        lines.extend(['', f"第{index}天 · {day.get('date', '日期待核实')}",
            ''.join(parts) or '当天休息与自由安排，具体活动待核实。'])
    lines.extend(['', '出发前复核开放时间、天气与交通安排。'])
    return {'summary': lead[:80], 'article': '\n'.join(lines)}
