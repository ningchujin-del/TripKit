"""将已核验公告与实际行程时段匹配，事件资料由工具提供。"""
from datetime import UTC, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo
from app.agents.schemas.travel_events import EventFeedResult, EventImpact, EventMonitorResult
from app.agents.services.observations import record_tool

LOCAL = ZoneInfo('Asia/Shanghai')


def itinerary_slots(state):
    attractions = {str(row.get('id') or row.get('attraction_id')): row
                   for row in state.get('destination', {}).get('attractions', [])}
    days = state.get('itinerary', {}).get('detailed_days', [])
    result = []
    for day in days:
        for item in day.get('activities', []):
            if item.get('activity_type') != 'attraction':
                continue
            start = datetime.fromisoformat(f"{day['date']}T{item['start_time']}").replace(tzinfo=LOCAL)
            end = datetime.fromisoformat(f"{day['date']}T{item['end_time']}").replace(tzinfo=LOCAL)
            ident = str(item.get('attraction_id'))
            row = attractions.get(ident, {})
            result.append({'day': day['day'], 'start': start, 'end': end, 'id': ident,
                'aliases': {ident, str(row.get('attraction_id', ident))},
                'name': item.get('activity_name', row.get('name', ''))})
    return result


def overlaps(start, end, event):
    return start < event.effective_to and end > event.effective_from


class TravelRiskCheck:
    name = 'TravelEventMonitor'
    responsibility = '监测已订阅的可信公告，识别当前攻略受影响安排并向主控提交变更。'
    prompt_file = 'travel_event_monitor.txt'
    output_schema = EventMonitorResult

    def __init__(self, tool):
        self.tool = tool

    @classmethod
    def prompt(cls):
        return (Path(__file__).resolve().parents[1] / 'prompts' / cls.prompt_file).read_text(encoding='utf-8')

    async def execute(self, state):
        try:
            feed = await self.tool.query(state['requirements'])
            feed = feed if isinstance(feed, EventFeedResult) else EventFeedResult.model_validate(feed)
        except Exception as exc:
            feed = EventFeedResult(status='unavailable', checked_at=datetime.now(UTC),
                                   notice='事件查询未完成，无法判断临时关闭、交通中断或官方预警。')
            record_tool('events.notices', 'unavailable', code='timeout' if isinstance(exc, TimeoutError) else 'query_failed')
        else:
            record_tool('events.notices', feed.status, fetched_at=feed.checked_at.isoformat(),
                        references=[event.event_id for event in feed.events])
        prior = state.get('event_memory_feed') or {}
        if feed.status == 'unavailable' and prior.get('events'):
            from app.agents.schemas.travel_events import TravelEvent
            ttl = timedelta(hours=getattr(self.tool, 'max_age_hours', 24))
            active = [event for event in map(TravelEvent.model_validate, prior['events'])
                      if event.status == 'active' and event.data_type == 'official_notice'
                      and event.effective_to > feed.checked_at >= event.updated_at
                      and feed.checked_at-event.updated_at <= ttl]
            if active:
                record_tool('events.notices', 'partial', source='specialist_memory', fetched_at=prior['checked_at'],
                            references=[event.event_id for event in active])
                feed = feed.model_copy(update={'status': 'partial', 'events': active,
                    'notice': '本次订阅暂不可用，已保留仍有效的上次官方公告，未取得其后的变化。'})
        return self.evaluate(state, feed)

    @staticmethod
    def evaluate(state, feed):
        slots = itinerary_slots(state)
        impacts, agents = [], set()
        now = feed.checked_at
        for event in feed.events:
            if (event.status != 'active' or event.region != state['requirements']['destination']
                    or event.effective_to <= now):
                continue
            if event.kind in ('scenic_closure', 'weather_alert'):
                for slot in slots:
                    if not overlaps(slot['start'], slot['end'], event):
                        continue
                    if not event.whole_region and not slot['aliases'].intersection(event.attraction_ids):
                        continue
                    action = event.kind == 'scenic_closure' or event.severity == 'severe'
                    impacts.append(EventImpact(event_id=event.event_id, kind=event.kind, day=slot['day'],
                        attraction_ids=[slot['id']], requires_replan=action,
                        reason=f'{event.title}；与当前景点时间及公告影响范围匹配。'))
                    if action:
                        agents.update(['itinerary', 'route_optimizer'])
            else:
                # 同时匹配路段端点和已选交通方式，避免把地铁故障误判为步行路段或其他城市的风险。
                by_day = {}
                for slot in slots:
                    by_day.setdefault(slot['day'], []).append(slot)
                actual_legs = state.get('transport_plan', {}).get('legs', [])
                for day, day_slots in by_day.items():
                    day_slots.sort(key=lambda slot: slot['start'])
                    for left, right in zip(day_slots, day_slots[1:]):
                        for leg in actual_legs:
                            if (leg.get('day') not in (None, day) or leg.get('origin') != left['name']
                                    or leg.get('destination') != right['name']):
                                continue
                            for target in event.routes:
                                if (target.origin != left['name'] or target.destination != right['name']
                                        or leg.get('transport_mode') not in target.transport_modes):
                                    continue
                                end = max(right['start'], left['end']+timedelta(minutes=1))
                                if not overlaps(left['end'], end, event):
                                    continue
                                impacts.append(EventImpact(event_id=event.event_id, kind=event.kind,
                                    day=day, route=target, requires_replan=True,
                                    reason=f'{event.title}；与当前路段、交通方式和转场时间匹配。'))
                                agents.update(['transport', 'route_optimizer'])
        affected = sorted({row.day for row in impacts if row.requires_replan})
        return EventMonitorResult(status=feed.status, checked_at=feed.checked_at, events=feed.events,
            impacts=impacts, affected_days=affected, needs_replan=bool(affected),
            retry_agents=sorted(agents), sources=feed.sources, notice=feed.notice)
