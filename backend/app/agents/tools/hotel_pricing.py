"""共享的酒店输入输出约定，金额由服务端用 Decimal 计算。"""
import hashlib
import json
import math
from decimal import Decimal, ROUND_HALF_UP
from app.core.agent_policy import cost_policy


def city_key(value):
    return value.strip().removesuffix('市')


def money(value):
    return float(Decimal(str(value)).quantize(Decimal('.01'), rounding=ROUND_HALF_UP))


def hotel_id(service, name, package, amount):
    return hashlib.sha256(f'{service}|{name}|{package}|{amount}'.encode()).hexdigest()[:24]


def decode_payload(raw):
    # ModelScope 经常把 JSON 作为字符串包在 structuredContent.result 中。
    for _ in range(4):
        if isinstance(raw, str):
            try:
                raw = json.loads(raw)
            except (ValueError, TypeError):
                return raw
        elif isinstance(raw, dict) and isinstance(raw.get('result'), (str, dict)):
            raw = raw['result']
        else:
            break
    return raw


def estimate_stay(hotel, requirements):
    nights = max(0, requirements['days'] - 1)
    people = requirements['people']
    if not nights or people < 1:
        return None
    capacity = hotel.get('room_capacity')
    verified = type(capacity) is int and 1 <= capacity <= 20 and bool(hotel.get('room_capacity_source'))
    guests_per_room = capacity if verified else cost_policy.get().assumed_guests_per_room
    rooms = math.ceil(people / guests_per_room)
    if hotel['price_kind'] == 'package_reference':
        package_nights = hotel.get('package_nights')
        if not package_nights:
            return None  # 套餐有效晚数未知时，无法折算每晚价格。
        units_per_room = math.ceil(nights / package_nights)
        paid_nights = units_per_room * package_nights
    else:
        units_per_room, paid_nights = nights, nights
    total = Decimal(str(hotel['price_cny'])) * rooms * units_per_room
    # 先按晚分配团队总金额的整数分，再除以人数。
    # 记账保留未舍入的人均分摊，展示总额时才舍入，避免人数为奇数时产生尾差。
    cents = int(total * 100)
    allocations = [float(Decimal(cents // nights + (i < cents % nights)) / 100 / people) for i in range(nights)]
    return dict(hotel_id=hotel['id'], hotel_name=hotel['name'], source=hotel['source'],
        price_kind=hotel['price_kind'], price_cny=hotel['price_cny'], nights=nights, rooms=rooms,
        guests_per_room=guests_per_room, guests_per_room_assumed=None if verified else guests_per_room,
        room_capacity_source=hotel['room_capacity_source'] if verified else 'planning_assumption',
        units_per_room=units_per_room, paid_nights_per_room=paid_nights,
        group_total_cny=money(total), per_person_total_cny=money(total / people),
        per_person_night_cny=money(total / people / nights), nightly_allocations=allocations,
        date_verified=False, fetched_at=hotel['fetched_at'], valid_until=hotel.get('valid_until'),
        source_tool=hotel.get('source_tool', ''),
        notice=(f'按来源记录的单房人数 {guests_per_room} 人估算' if verified else
                f'按每间暂住 {guests_per_room} 人估算，房型容量待核实')+'，指定日期房态、预约限制及额外收费尚未核实')


def choose_hotel(hotels, requirements, preferred=''):
    priced = [(hotel, estimate_stay(hotel, requirements)) for hotel in hotels]
    priced = [(hotel, quote) for hotel, quote in priced if quote]
    if not priced:
        return None
    # 模型所选酒店须属于已有候选且住宿费用符合预算，否则选择全程估算价格最低的候选。
    affordable = [pair for pair in priced if pair[1]['group_total_cny'] <= requirements['budget'] * requirements['people']]
    available = affordable or priced
    return next((pair for pair in available if pair[0]['id'] == preferred),
                min(available, key=lambda pair: (pair[1]['group_total_cny'], pair[0]['id'])))
