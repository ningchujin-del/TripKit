import json
import re
from dataclasses import dataclass
from hashlib import sha256


from app.core.agent_policy import execution_policy, route_policy
from app.agents.services.observations import evidence_is_current


RULE_CODES = {'insufficient_main_attractions', 'too_many_main_attractions', 'ineligible_main_attraction',
              'repeated_main_site', 'repeated_main_area', 'unverified_main_area',
              'invalid_optional_stop', 'public_transit_too_long', 'public_transit_unverified',
              'excluded_attraction', 'insufficient_transfer_buffer'}


def route_request_signature(state):
    points = [(row.get('id'), row.get('name'), row.get('address'), row.get('location'),
               row.get('longitude'), row.get('latitude'), row.get('coordinate_system'))
              for row in state.get('destination', {}).get('attractions', [])]
    points.sort(key=lambda point: str(point[0]))
    data = {'requirements': state['requirements'], 'constraints': state.get('event_constraints') or {},
            'points': points, 'route_policy': route_policy.get().model_dump()}
    return sha256(json.dumps(data, sort_keys=True, ensure_ascii=False, default=str).encode()).hexdigest()


def current_route_observations(state, restored=None):
    signature = route_request_signature(state)
    rows = list((state.get('destination') or {}).get('transit_observations', []))
    for observation in (state.get('itinerary_route_observations') or {}, restored or {}):
        if observation.get('signature') == signature:
            rows.extend(observation.get('legs', []))
    ttl = execution_policy.get().route_quote_ttl_seconds
    return [row for row in rows if row.get('minutes') is not None and evidence_is_current(row.get('fetched_at'), ttl)]


def _key(value):
    return re.sub(r'[\s·（）()]', '', value or '').removesuffix('市')


@dataclass(frozen=True)
class PlanningArea:
    district: str
    adcode: str
    business_area: str
    region: str
    city: str

    @property
    def label(self):
        return self.business_area or self.district or self.region

    def overlaps(self, other):
        if self.business_area and other.business_area:
            return _key(self.business_area) == _key(other.business_area) and not (
                self.adcode and other.adcode and self.adcode != other.adcode)
        if self.adcode and other.adcode:
            return self.adcode == other.adcode
        own_labels = {_key(value.removeprefix(self.city.removesuffix('市') + '市'))
                      for value in (self.district, self.region, self.business_area) if value}
        other_labels = {_key(value.removeprefix(other.city.removesuffix('市') + '市'))
                        for value in (other.district, other.region, other.business_area) if value}
        return bool(own_labels & other_labels)


def planning_area(row, city):
    def label(*keys):
        for key in keys:
            value = row.get(key)
            if not isinstance(value, str):
                continue
            value = value.strip()
            if (_key(value) not in ('', _key(city), '全市', '市区', '未知', '待核实', 'unknown', '[]', 'None')
                    and not value.isdigit() and not value.endswith(('省', '自治区', '特别行政区'))):
                return value
        return ''

    adcode = str(row.get('adcode') or '').strip()
    if not re.fullmatch(r'\d{6}', adcode) or adcode.endswith('00'):
        adcode = ''
    area = PlanningArea(label('district', 'adname'), adcode,
                        label('business_area', 'businessArea', 'businessarea'), label('region'), city)
    return area if area.label or adcode else None


def main_attraction(category, typecode='', name=''):
    return (not str(typecode or '').startswith(('05', '06')) and
            not any(word in str(category or '') for word in ('餐饮', '购物', '美食', '餐厅', '商场')) and
            not re.search(r'直饮水|冲沙池|停车场|售票处|公共厕所|公厕', name or ''))


def site_identity(city, name, poi_id=''):
    base = re.split(r'[-－—–]', name, maxsplit=1)[0].strip() or name
    city_key = city.removesuffix('市')
    base = base.removeprefix(city_key + '市').removeprefix(city_key)
    return re.sub(r'[\s·（）()]', '', base), str(poi_id or '')


def same_site(left, right):
    return any(a and a == b for a, b in zip(left, right))


def day_constraints(days, areas, eligible, travel_days, sites):
    seen = []
    for day, main, optional in sorted(days):
        if len(set(main) & eligible) < route_policy.get().min_main_stops:
            yield ('insufficient_main_attractions', day, f'第{day}天少于{route_policy.get().min_main_stops}个可计入的主景点，请从已核验候选补齐。')
        if len(main) > route_policy.get().target_main_stops:
            yield ('too_many_main_attractions', day, f'第{day}天最多{route_policy.get().target_main_stops}个主景点，其余同片区停留只可作为顺路备选。')
        if set(main) - eligible:
            yield ('ineligible_main_attraction', day, f'第{day}天包含无法计入主景点的停留，请核对类型和景点资料。')
        identities = [sites[ident] for ident in main if ident in sites]
        if any(same_site(site, other) for index, site in enumerate(identities) for other in identities[index+1:]):
            yield ('repeated_main_site', day, f'第{day}天把同一景区及其子点分别计为主景点，请更换其中一处。')
        current = list(dict.fromkeys(areas.get(ident) for ident in main if ident in eligible))
        if travel_days > 1 and None in current:
            yield ('unverified_main_area', day, f'第{day}天有主景点片区待核实，请换用片区已确认的景点。')
        current = [area for area in current if area]
        for other_day, previous in seen:
            repeated = next((area for area in current if any(area.overlaps(other) for other in previous)), None)
            if repeated:
                yield ('repeated_main_area', day, f'第{other_day}天与第{day}天主景点片区重复（{repeated.label or "同一行政片区"}），请重新分配。')
        seen.append((day, current))
        if any(not areas.get(ident) or not any(areas[ident].overlaps(area) for area in current) for ident in optional):
            yield ('invalid_optional_stop', day, f'第{day}天的顺路备选需要与当天主景点位于同片区。')


def transit_minutes(leg, *, verified_only=False):
    if not leg:
        return None
    mode = leg.get('transport_mode') or ''
    candidates = [row for row in [leg, *(leg.get('alternatives') or [])]
                  if any(word in (row.get('transport_mode') or '') for word in ('公交', '地铁', '公共交通'))
                  and row.get('duration') is not None]
    verified = [row for row in candidates if row.get('duration_source', row.get('source')) == 'amap_mcp']
    if verified_only:
        return min(row['duration'] for row in verified) if verified else None
    if candidates:
        return min(row['duration'] for row in verified or candidates)
    if mode == '步行' or not mode:
        return leg.get('duration')
    return None

_RANGES = re.compile(r'(\d{1,2}):(\d{2})\s*[-—–~至到]\s*(\d{1,2}):(\d{2})')
_WEEKDAYS = dict(zip('一二三四五六日天', (0, 1, 2, 3, 4, 5, 6, 6)))


def opening_windows(text):
    windows = []
    for sh, sm, eh, em in _RANGES.findall(text or ''):
        sh, sm, eh, em = map(int, (sh, sm, eh, em))
        start, end = sh*60+sm, eh*60+em
        if sh < 24 and sm < 60 and em < 60 and start < end <= 1440:
            windows.append((start, end))
    return windows


def open_on_weekday(text, day):
    text = text or ''
    weekday = day.weekday()
    ranges = re.findall(r'周([一二三四五六日天])\s*[-—–~至到]\s*(?:周)?([一二三四五六日天])', text)
    if ranges and not any((weekday-_WEEKDAYS[first]) % 7 <= (_WEEKDAYS[last]-_WEEKDAYS[first]) % 7
                          for first, last in ranges):
        return False
    closed = re.findall(r'(?:每)?周([一二三四五六日天])[^，。；;]{0,8}(?:闭馆|闭园|不开放|休息)', text)
    return all(weekday != _WEEKDAYS[day] for day in closed)

_REPLACE_EXISTING_PATTERNS = (
    re.compile(r'(?:原来|原有|原来的|当前|这些|现有).{0,12}(?:景点|游览点).{0,12}(?:不满意|不喜欢|换一批|重新推荐|重新选|替换)'),
    re.compile(r'(?:景点|游览点).{0,12}(?:不满意|不喜欢).{0,12}(?:换一批|重新推荐|重新选|重新生成)'),
    re.compile(r'(?:换一批|重新推荐一批|重新选一批)(?:已选|原有|当前|这些)?(?:景点|游览点)?'),
    re.compile(r'第\s*\d+\s*天.{0,12}(?:景点|游览点).{0,10}(?:不满意|不喜欢|换一批|重排|重新推荐)'),
)


def requests_existing_attractions_replaced(instruction):
    text = str(instruction or '').strip()
    return any(pattern.search(text) for pattern in _REPLACE_EXISTING_PATTERNS)


def explicitly_requested_days(instruction):
    return list(dict.fromkeys(int(value) for value in
        re.findall(r'第\s*(\d+)\s*天', str(instruction or ''))))


def has_unresolved_partial_scope(instruction):
    return bool(re.search(r'某天|某一天|其中一天|其中几天|部分日期|某几天|指定日期|只改其中',
                          str(instruction or '')))


def current_itinerary_attractions(state):
    itinerary = state.get('itinerary') or {}
    destination = state.get('destination') or {}
    names = {str(row.get('id')): row.get('name') for row in destination.get('attractions', [])}
    rows = []
    seen = set()
    for day in itinerary.get('days', []):
        day_no = day.get('day')
        for visit in day.get('visits', []):
            attraction_id = str(visit.get('attraction_id') or '')
            if not attraction_id:
                continue
            key = (day_no, attraction_id)
            if key in seen:
                continue
            seen.add(key)
            rows.append({'day': day_no, 'attraction_id': attraction_id,
                         'name': names.get(attraction_id) or visit.get('name') or ''})
    if rows:
        return rows
    for day in itinerary.get('detailed_days', []):
        day_no = day.get('day')
        for activity in day.get('activities', []):
            if activity.get('activity_type') != 'attraction':
                continue
            attraction_id = str(activity.get('attraction_id') or '')
            if not attraction_id:
                continue
            key = (day_no, attraction_id)
            if key in seen:
                continue
            seen.add(key)
            rows.append({'day': day_no, 'attraction_id': attraction_id,
                         'name': activity.get('activity_name') or names.get(attraction_id) or ''})
    return rows


def match_existing_attraction_names(names, existing):
    """在用户当前行程中精确匹配请求移除的地点。"""
    matches = []
    for name in names:
        target = _normalize_name(name)
        rows = [row for row in existing if _normalize_name(row.get('name')) == target]
        identifiers = {row['attraction_id'] for row in rows}
        if not rows:
            raise ValueError(f'当前攻略中没有找到“{name}”，请核对景点名称后重试')
        if len(identifiers) > 1:
            days = '、'.join(str(day) for day in sorted({row['day'] for row in rows}))
            raise ValueError(f'“{name}”在当前攻略中对应多个景点（第{days}天），请说明要替换的日期')
        matches.extend(rows)
    return matches


def _normalize_name(value):
    return re.sub(r'[\s·（）()]', '', str(value or '')).casefold()
