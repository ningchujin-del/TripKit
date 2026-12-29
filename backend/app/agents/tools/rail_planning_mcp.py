"""根据 12306 实际返回的票务记录规划车次，由程序负责计算。"""
import json
import re
import math
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo


def _rows(value, depth=0):
    if depth > 6:
        return
    if isinstance(value, list):
        for row in value[:100]:
            yield from _rows(row, depth+1)
    elif isinstance(value, dict):
        if any(key in value for key in ('station_train_code', 'start_train_code', 'train_code', 'train_no', 'trainCode')):
            yield value
        for row in value.values():
            if isinstance(row, (dict, list)):
                yield from _rows(row, depth+1)


def rail_plan(report, requirements):
    result = dict(status=report.get('status', 'not_configured'), source='rail_12306',
        origin=requirements.get('origin', ''), destination=requirements['destination'],
        date=requirements['departure'], fetched_at=report.get('fetched_at'), options=[],
        notice=report.get('notice') or '尚未查询车次', booking_url='https://www.12306.cn/index/',
        included_in_budget=False, booking_performed=False)
    if report.get('error_code'):
        result['error_code'] = report['error_code']
    if result['status'] not in ('available', 'partial'):
        return result
    seen = set()
    mismatched_dates = set()
    for response in report.get('responses', []):
        try:
            payload = json.loads(response['text'])
        except (ValueError, TypeError):
            continue
        args = response.get('arguments') or {}
        query_date = args.get('date') or args.get('train_date') or args.get('departure_date')
        for row in _rows(payload):
            # Joooook/12306-mcp 的 TicketInfo 使用 start_train_code 和 start_date。
            # 来源返回的日期与查询不符时，保留该差异供校验。
            stamp = str(row.get('date') or row.get('train_date') or row.get('start_date') or row.get('start_train_date') or query_date or '')
            if len(stamp) == 8 and stamp.isdigit():
                stamp = f'{stamp[:4]}-{stamp[4:6]}-{stamp[6:]}'
            code = str(row.get('station_train_code') or row.get('start_train_code') or row.get('train_code') or row.get('trainCode') or '')
            origin = row.get('from_station_name') or row.get('from_station')
            destination = row.get('to_station_name') or row.get('to_station')
            departure = row.get('start_time') or row.get('departure_time')
            arrival = row.get('arrive_time') or row.get('arrival_time')
            if stamp and stamp != requirements['departure']:
                mismatched_dates.add(stamp)
            if (stamp != requirements['departure'] or not re.fullmatch(r'[A-Z]?\d{1,5}', code)
                    or not isinstance(origin, str) or not isinstance(destination, str)
                    or not re.fullmatch(r'(?:[01]\d|2[0-3]):[0-5]\d', str(departure))
                    or not re.fullmatch(r'(?:[01]\d|2[0-3]):[0-5]\d', str(arrival))):
                continue
            key = (code, origin, destination, departure)
            if key in seen:
                continue
            seen.add(key)
            seats = row.get('seats') or {key:row[key] for key in ('ze_num', 'zy_num', 'swz_num', 'yz_num', 'wz_num') if key in row}
            prices = []
            for price in row.get('prices', [])[:20] if isinstance(row.get('prices'), list) else []:
                if not isinstance(price, dict) or not isinstance(price.get('seat_name'), str):
                    continue
                amount = price.get('price')
                if isinstance(amount, bool) or not isinstance(amount, (int, float)) or not math.isfinite(amount) or amount <= 0:
                    continue
                prices.append(dict(seat_name=price['seat_name'][:40], price_cny=round(amount, 2),
                    availability=str(price['num'] if price.get('num') is not None else '未知')[:40], price_basis='参考价'))
            if not seats and prices:
                seats = {p['seat_name']:p['availability'] for p in prices}
            duration = str(row.get('lishi') or row.get('duration') or '')
            result['options'].append(dict(train_code=code, origin=origin, destination=destination,
                departure_time=departure, arrival_time=arrival, date=stamp,
                duration=duration if re.fullmatch(r'\d{1,3}:[0-5]\d', duration) else None,
                seats=seats if isinstance(seats, (dict, list)) else {},
                prices=prices,
                price_notice='票价为12306查询参考价，以实际支付页面为准',
                source_tool=response['tool']))
            if len(result['options']) >= 12:
                break
        if len(result['options']) >= 12:
            break
    result['options'].sort(key=lambda row: row['departure_time'])
    today = datetime.now(ZoneInfo('Asia/Shanghai')).date()
    result['sale_window_notice'] = ('出行日期可能尚未进入通常15天预售范围，请以12306公布的起售日期和时刻为准。'
        if date.fromisoformat(requirements['departure']) > today+timedelta(days=14) else '余票随时变化；请在12306确认乘车人、车站和日期后自行购票。')
    result.update(status='available' if result['options'] else 'unverified',
        notice='以下为实际查询到且日期匹配的车次参考；未执行购票，票价未计入本攻略预算。' if result['options'] else '工具返回了内容，但未提取到日期可核对的车次，不生成班次或余票。')
    if not result['options'] and report.get('lookup_failure'):
        result['notice'] = report['lookup_failure']
    if mismatched_dates:
        result['date_notice'] = '部分返回日期与出行日期不一致，已排除这些车次；请在12306核实乘车日期。'
    return result


async def query_rail(gateway, requirements):
    from app.agents.tools.mcp_gateway import report

    origin = requirements.get('origin', '').removesuffix('市')
    destination = requirements['destination'].removesuffix('市')
    today = datetime.now(ZoneInfo('Asia/Shanghai')).date()
    departure = date.fromisoformat(requirements['departure'])
    if not origin or origin == destination:
        notice = '未提供出发城市，待核实出发地后查询车次。' if not origin else '同城行程，无需查询城际车次。'
        return report(gateway.config, 'rail_12306', status='skipped', notice=notice)
    if not today <= departure <= today+timedelta(days=14):
        notice = ('出行日期已过，无法查询当日实时车次及余票。' if departure < today else
                  '出行日期超出当前查询预售范围，请在起售后核实车站、车次、票价与余票。')
        return report(gateway.config, 'rail_12306', status='skipped', notice=notice)
    stations = await gateway.call_read('rail_12306', 'get-station-code-of-citys', {'citys': f'{origin}|{destination}'}, requirements=requirements)
    primary = stations
    for response in stations.get('responses', []):
        try:
            rows = json.loads(response['text'])
            start = rows[origin]['station_code']
            end = rows[destination]['station_code']
        except (KeyError, TypeError, ValueError):
            continue
        if not all(isinstance(code, str) and re.fullmatch('[A-Z]{3}', code) for code in (start, end)):
            continue
        result = await gateway.call_read('rail_12306', 'get-tickets', {
            'date': departure.isoformat(), 'fromStation': start, 'toStation': end,
            # MCP 参数结构只接受 G/D/Z/T/K/O/F/S。
            # 不支持的 C 会在出票查询开始前导致整个请求被拒绝。
            'trainFilterFlags': 'GD', 'limitedNum': 8, 'format': 'json',
        }, requirements=requirements)
        if rail_plan(result, requirements)['options']:
            await gateway._event(result)
            return result
        primary = result
        break
    alternate = await gateway.query('rail_12306', requirements)
    if rail_plan(alternate, requirements)['options']:
        return alternate
    reason = primary.get('notice') or '站码或车次回执不足'
    if primary is stations:
        reason = '未取得匹配的出发和到达站码。'+reason
    notice = f'{reason}；补查：{alternate.get("notice", "未取得结果")}。请向12306核实日期、车站、车次、票价和余票。'
    return {**alternate, 'error_code': alternate.get('error_code') or primary.get('error_code'),
            'notice': notice, 'lookup_failure': notice}
