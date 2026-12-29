"""计算明确的目的地停留时间窗，行程预留与铁路实查时刻分别处理。"""
from datetime import date, timedelta


def intercity_plan(requirements, rail=None):
    origin = requirements.get('origin') or requirements.get('departure_city') or ''
    destination = requirements.get('destination') or ''
    if not origin or origin.removesuffix('市') == destination.removesuffix('市'):
        return {'required': False}
    days = requirements.get('days') or requirements.get('travel_days') or 1
    stamp = str(requirements.get('departure') or requirements.get('travel_date') or '')
    try:
        return_date = (date.fromisoformat(stamp)+timedelta(days=days-1)).isoformat()
    except ValueError:
        return_date = None  # 缺少的日期保留未知。
    return {'required': True, 'origin': origin, 'destination': destination,
        'departure_date': stamp or None, 'return_date': return_date,
        'arrival_local_start': '11:00' if days == 1 else '14:00',
        'return_local_end': '16:00' if days == 1 else '14:00',
        'return_buffer_minutes': 240 if days == 1 else 300,
        'source': 'planning_reservation', 'schedule_verified': False,
        'fare_cny': None, 'included_in_budget': False,
        'notice': '首日上午与末日下午预留为城际出行窗口，属于规划假设，非实际车次或耗时。'
                  '请确认抵达、返程时刻后调整；往返票价未知，未计入预算，未购票。',
        'rail_status': (rail or {}).get('status', 'not_configured')}


def local_window(plan, day, days):
    if not plan.get('required'):
        return 9*60, 21*60
    start = minutes(plan.get('arrival_local_start', '14:00')) if day == 1 else 9*60
    end = minutes(plan.get('return_local_end', '14:00')) if day == days else 21*60
    return start, end


def minutes(value):
    hour, minute = str(value).split(':')
    return int(hour)*60+int(minute)


def travelling_meal(plan, day, days, meal_type):
    start, end = local_window(plan, day, days)
    minute = {'breakfast': 8*60, 'lunch': 12*60, 'dinner': 18*60}[meal_type]
    return bool(plan.get('required') and not start <= minute < end)
