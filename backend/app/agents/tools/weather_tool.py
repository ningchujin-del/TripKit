"""公开天气预报工具，预报覆盖范围之外的日期保留未知。"""
from datetime import UTC, date, datetime, timedelta
import os
from pathlib import Path
from zoneinfo import ZoneInfo
import httpx
from dotenv import dotenv_values
from app.services.geography import city_reference


class WeatherTool:
    def __init__(self, enabled=True):
        self.enabled = enabled

    async def query(self, requirements):
        start = date.fromisoformat(requirements['departure'])
        dates = [(start+timedelta(days=i)).isoformat() for i in range(requirements['days'])]
        empty = {'status': 'unavailable', 'source': 'Open-Meteo', 'fetched_at': datetime.now(UTC).isoformat(),
                 'days': {day: {'label': '暂无预报', 'low': None, 'high': None, 'rain': None} for day in dates},
                 'notice': '未取得对应日期预报，请在出行前复核天气。'}
        today = datetime.now(UTC).date()
        if not self.enabled:
            empty['notice'] = '管理员已停用外部天气查询，请在出行前核实天气。'
            return empty
        if start > today+timedelta(days=15) or start+timedelta(days=len(dates)-1) < today:
            empty['notice'] = '出行日期超出天气预报覆盖范围，未生成虚构气温。'
            return empty
        try:
            async with httpx.AsyncClient(timeout=12) as client:
                reference = city_reference(requirements['destination'])
                if reference['longitude'] is not None:
                    location = reference
                else:
                    geo = await client.get('https://geocoding-api.open-meteo.com/v1/search', params={
                        'name': requirements['destination'], 'count': 1, 'language': 'zh', 'format': 'json'})
                    geo.raise_for_status()
                    results = geo.json().get('results', [])
                    if not results:
                        return empty
                    location = results[0]
                response = await client.get('https://api.open-meteo.com/v1/forecast', params={
                    'latitude': location['latitude'], 'longitude': location['longitude'], 'timezone': 'auto',
                    'forecast_days': 16, 'wind_speed_unit': 'kmh',
                    'daily': 'temperature_2m_max,temperature_2m_min,precipitation_probability_max,weather_code,wind_speed_10m_max'})
                response.raise_for_status()
                daily = response.json()['daily']
                found = 0
                for i, day in enumerate(daily['time']):
                    if day not in empty['days']:
                        continue
                    low, high, rain = daily['temperature_2m_min'][i], daily['temperature_2m_max'][i], daily['precipitation_probability_max'][i]
                    if any(value is None for value in (low, high, rain)):
                        continue
                    code = daily['weather_code'][i]
                    label = ('晴' if code == 0 else '多云' if code in (1, 2, 3) else '雾' if code in (45, 48)
                             else '毛毛雨' if code in (51, 53, 55, 56, 57) else '雨' if code in (61, 63, 65, 66, 67)
                             else '雪' if code in (71, 73, 75, 77, 85, 86) else '阵雨' if code in (80, 81, 82)
                             else '雷暴' if code in (95, 96, 99) else '请查看详细预报')
                    winds = daily.get('wind_speed_10m_max', [])
                    empty['days'][day] = {'label': label, 'low': low, 'high': high, 'rain': rain,
                        'wind_kmh': winds[i] if i < len(winds) else None, 'data_type': 'forecast',
                        'source_updated_at': None}
                    found += 1
                empty['status'] = 'available' if found == len(dates) else 'partial' if found else 'unavailable'
                empty['notice'] = '预报可能变化；未覆盖日期保持未知。暴雨、降雪等情况应及时调整室外活动。'
                empty['location'] = {key: location.get(key) for key in ('name', 'country', 'latitude', 'longitude')}
                return empty
        except (httpx.HTTPError, ValueError, KeyError, TypeError, IndexError):
            return empty


class OpenWeatherFallback:
    async def query(self, requirements):
        start = date.fromisoformat(requirements['departure'])
        dates = {start+timedelta(days=offset) for offset in range(requirements['days'])}
        result = dict(status='unavailable', source='unknown', days={}, fetched_at=datetime.now(UTC).isoformat(),
                      notice='未取得对应日期预报，请在出行前核实天气。')
        zone = ZoneInfo('Asia/Shanghai')
        today = datetime.now(zone).date()
        if not any(today <= day <= today+timedelta(days=5) for day in dates):
            return result
        env_file = Path(__file__).resolve().parents[3] / '.env'
        key = os.environ.get('OPENWEATHER_API_KEY') or dotenv_values(env_file).get('OPENWEATHER_API_KEY')
        location = city_reference(requirements['destination'])
        if not key or location.get('latitude') is None or location.get('longitude') is None:
            return result
        try:
            async with httpx.AsyncClient(timeout=10, follow_redirects=False) as client:
                response = await client.get('https://api.openweathermap.org/data/2.5/forecast', params={
                    'lat': location['latitude'], 'lon': location['longitude'], 'appid': key,
                    'units': 'metric', 'lang': 'zh_cn',
                })
                response.raise_for_status()
            for row in response.json().get('list', [])[:40]:
                day = datetime.fromtimestamp(row['dt'], zone).date()
                if day not in dates or day < today:
                    continue
                low, high = row['main']['temp_min'], row['main']['temp_max']
                label = row['weather'][0]['description']
                if not -90 <= low <= high <= 65 or not label:
                    continue
                rain = row.get('pop')
                day_data = result['days'].setdefault(day.isoformat(), dict(label=label, low=low, high=high,
                    rain=None, source='openweather_fallback', data_type='forecast'))
                day_data['low'] = min(day_data['low'], low)
                day_data['high'] = max(day_data['high'], high)
                if type(rain) in (int, float) and 0 <= rain <= 1:
                    probability = round(100*rain, 2)
                    day_data['rain'] = max(day_data['rain'] or 0, probability)
                if any(word in label for word in ('雨', '雷', '雪')):
                    day_data['label'] = label
        except (httpx.HTTPError, ValueError, KeyError, TypeError, IndexError, AttributeError):
            pass
        if result['days']:
            result.update(source='openweather_fallback', status='available' if len(result['days']) == len(dates) else 'partial',
                          notice='温度范围来自备用服务的三小时预报，未覆盖日期待核实。')
        return result
