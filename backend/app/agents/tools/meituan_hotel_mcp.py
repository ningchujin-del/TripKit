"""美团酒店优惠 MCP 适配器，已观察到的工具为 hotel_deals(city, brand, sort)。"""
import re
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation
from .hotel_pricing import decode_payload, money, hotel_id, city_key


class MeituanHotelTool:
    service = 'meituan_hotel'

    def __init__(self, gateway):
        self.gateway = gateway

    async def query(self, requirements):
        city = city_key(requirements['destination'])
        report = await self.gateway.call_read(self.service, 'hotel_deals',
            dict(city=city, brand='', sort='price'))
        hotels = []
        for response in report.get('responses', []):
            data = decode_payload(response['text'])
            rows = data.get('hotels', []) if isinstance(data, dict) else []
            for row in rows[:100]:
                if not isinstance(row, dict):
                    continue
                # 供应商对全国通用优惠也会回填查询城市。
                # 核对酒店位置时还需其他依据。
                name = str(row.get('poiName') or '').strip()
                package = str(row.get('name') or '').strip()
                if not city or city not in name or city_key(str(row.get('city') or '')) != city:
                    continue
                try:
                    amount = Decimal(str(row.get('sellPrice')))
                    if not amount.is_finite() or not 0 < amount <= 1_000_000:
                        continue
                    valid = date.fromisoformat(str(row.get('validUntil')))
                    # 到期日仅表示可能有效的最晚日期。
                    # 所选入住日期的库存须另行核实。
                    last_night = date.fromisoformat(requirements['departure']) + timedelta(days=max(0, requirements['days'] - 2))
                    if valid < last_night:
                        continue
                except (InvalidOperation, ValueError, TypeError):
                    continue
                matches = re.findall(r'(?<!\d)(\d{1,2})\s*晚', package)
                nights = int(matches[0]) if len(set(matches)) == 1 else 2 if '双晚' in package else None
                if nights is not None and not 1 <= nights <= 30:
                    nights = None
                capacity = row.get('roomCapacity')
                verified_capacity = type(capacity) is int and 1 <= capacity <= 20
                hotels.append(dict(id=hotel_id(self.service, name, package, amount), name=name[:200],
                    city=city, package_name=package[:500], price_cny=money(amount),
                    price_kind='package_reference', package_nights=nights,
                    valid_until=valid.isoformat(), source=self.service, source_tool=response.get('tool', 'hotel_deals'),
                    fetched_at=report['fetched_at'],
                    address=str(row.get('address') or row.get('poiAddress') or '')[:300],
                    latitude=_coordinate_value(row.get('latitude') or row.get('lat'), -90, 90),
                    longitude=_coordinate_value(row.get('longitude') or row.get('lng'), -180, 180),
                    category=str(row.get('type') or row.get('hotelType') or '')[:100],
                    amenities=[str(value)[:80] for value in row.get('amenities', [])[:20]
                               if isinstance(value, (str, int, float))] if isinstance(row.get('amenities'), list) else [],
                    room_capacity=capacity if verified_capacity else None,
                    room_capacity_source='meituan_hotel:roomCapacity' if verified_capacity else None,
                    date_verified=False, notice='套餐参考价；指定日期房态、入住限制及加价规则待核实'))
        # 持久化数据须排除促销签名、追踪链接和供应商原始页面载荷。
        report['responses'] = []
        if report['status'] == 'available':
            report.update(status='available' if hotels else 'no_result',
                notice=f'查询到 {len(hotels)} 个本市酒店套餐；均为参考价，非指定日期可售报价' if hotels else '未取得城市与有效期均匹配的酒店套餐')
        report['hotels'] = hotels
        await self.gateway._event(report)
        return report


def _coordinate_value(value, minimum, maximum):
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if minimum <= number <= maximum else None
