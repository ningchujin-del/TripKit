"""所属城市是硬性约束，地理距离是优化目标。"""
import re
from app.core.agent_policy import route_policy


def city_route_policy(city):
    return {
        'destination_city': city,
        'require_verified_city_membership': True,
        'max_leg_distance_km': None,
        'max_daily_distance_km': None,
        'max_total_distance_km': None,
        'city_center_radius_km': None,
        'max_public_transit_leg_minutes': route_policy.get().max_transit_minutes,
        'min_main_attractions_per_day': route_policy.get().min_main_stops,
        'target_main_attractions_per_day': route_policy.get().target_main_stops,
        'transfer_buffer_minutes': route_policy.get().transfer_buffer_minutes,
        'main_areas_must_be_distinct_across_days': True,
        'cross_district_travel_allowed': True,
        'distance_is_soft_objective': True,
    }


def is_distance_advice(issue):
    """只有程序策略定义的距离和区域阈值才可作为硬性规则。"""
    code = issue.get('code', '').lower()
    if code in {'destination_mismatch', 'city_mismatch', 'out_of_city', 'outside_city'}:
        return False
    return any(token in code for token in (
        'distance', 'scattered', 'too_far', 'route_spread', 'cross_area',
        'cross_district', 'radius', 'route_length', 'long_route',
    )) or bool(re.search(
        r'(距离|路程|里程).{0,30}(过远|过长|太长|超出|超过|上限|限制)|'
        r'跨.{0,3}(区域|行政区|辖区)|过于分散|景点.{0,8}(太分散|过分散)',
        issue.get('message', ''),
    ))
