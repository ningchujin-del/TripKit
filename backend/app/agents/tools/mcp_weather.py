"""从已配置的 MCP 服务解析并匹配指定日期的墨迹天气预报。"""
import math
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo
from app.agents.tools.weather_tool import OpenWeatherFallback, WeatherTool
from app.agents.tools.mcp_gateway import report
from app.services.moji_weather import decode_moji_payload
from app.services.geography import city_reference


class MCPWeatherTool:
    def __init__(self, gateway, enabled=True, fallback=None):
        self.gateway, self.enabled = gateway, enabled
        self.fallback = fallback or OpenWeatherFallback()

    async def query(self, requirements):
        if not self.enabled:
            result = await WeatherTool(enabled=False).query(requirements)
            result['mcp'] = report(self.gateway.config, 'weather_forecast', status='disabled', notice='管理员已停用外部天气查询')
            return result
        start = date.fromisoformat(requirements['departure'])
        today = datetime.now(ZoneInfo('Asia/Shanghai')).date()
        stamps = [(start+timedelta(days=i)).isoformat() for i in range(requirements['days'])]
        days = {stamp: dict(label='暂无预报', low=None, high=None, rain=None, source='unknown') for stamp in stamps}
        from app.services.moji_city import moji_city_id
        city_id = moji_city_id(requirements.get('destination'))
        result = report(self.gateway.config, 'weather_forecast')
        if result['status'] == 'configured' and start <= today+timedelta(days=14) and stamps[-1] >= today.isoformat():
            result = await self.gateway.query('weather_forecast', requirements)
        accepted = copy_forecast_days(result, days, requirements['destination'], today, city_id)
        if accepted:
            result.update(status='available' if accepted == len(days) else 'partial', notice='已取得可验证的逐日预报，未覆盖日期保持未知')
            await self.gateway._event(result)
            if accepted < len(days) and self.gateway.config.weather_mcp_fallback_enabled:
                fallback = await self.fallback.query(requirements)
                for stamp, row in fallback.get('days', {}).items():
                    if stamp in days and days[stamp]['source'] == 'unknown' and row.get('source') == 'openweather_fallback':
                        days[stamp] = row
            covered = sum(row['source'] != 'unknown' for row in days.values())
            return dict(status='available' if covered == len(days) else 'partial', source='weather_mcp',
                        fetched_at=result['fetched_at'], days=days, mcp=result,
                        notice='来自已调用 MCP 工具的日期预报；未覆盖日期保持未知，请在出发前更新。')
        if result['responses']:
            result.update(status='no_result', notice='工具已返回结果，但未取得可验证的出行日期逐日预报')
        await self.gateway._event(result)
        if self.gateway.config.weather_mcp_fallback_enabled:
            fallback = await self.fallback.query(requirements)
            fallback['mcp'] = result
            fallback['notice'] = '天气服务未取得有效逐日预报，已尝试备用预报。'+fallback['notice']
            return fallback
        return dict(status='unavailable', source='unknown', fetched_at=result['fetched_at'], days=days, mcp=result,
                    notice='MCP 未取得可验证的出行日期预报，备用查询已关闭；未生成虚构天气。')

def copy_forecast_days(report, days, city, today, city_id=None):
    for response in report.get('responses', []):
        payload = decode_moji_payload(response.get('text', ''))
        if not isinstance(payload, dict):
            continue
        data = payload.get('data') or {}
        forecasts = (payload.get('forecast') or payload.get('forecasts') or payload.get('daily')
                     or (data.get('forecast') if isinstance(data, dict) else None)
                     or (data.get('forecasts') if isinstance(data, dict) else None)
                     or (data.get('daily') if isinstance(data, dict) else None)
                     or (data if isinstance(data, list) else []))
        if isinstance(forecasts, dict):
            forecasts = forecasts.get('forecasts') or forecasts.get('daily') or []
        if isinstance(forecasts, dict):
            forecasts = [dict(value, date=key) for key, value in forecasts.items() if isinstance(value, dict)]
        if not forecasts and any(key in payload for key in ('date', 'fxDate', 'forecastDate', 'predictDate')):
            forecasts = [payload]
        for row in forecasts:
            if not isinstance(row, dict):
                continue
            stamp = row.get('date') or row.get('fxDate') or row.get('forecastDate') or row.get('predictDate')
            day_label = row.get('conditionDay') or row.get('description') or row.get('textDay') or row.get('weather') or row.get('dayWeather') or row.get('wea')
            night_label = row.get('conditionNight')
            label = f'{day_label} / 夜间{night_label}' if isinstance(night_label, str) and night_label and night_label != day_label else day_label
            if isinstance(stamp, str) and len(stamp) == 10 and stamp[4] == '-' and stamp[7] == '-':
                pass
            elif isinstance(stamp, str) and len(stamp) == 8 and stamp.isdigit():
                stamp = f'{stamp[:4]}-{stamp[4:6]}-{stamp[6:]}'
            else:
                continue
            city_data = data.get('city', {}) if isinstance(data, dict) else {}
            if not city_data and isinstance(payload.get('city'), dict):
                city_data = payload['city']
            response_city = row.get('city') or row.get('cityName') or city_data.get('name') or city
            response_city_id = row.get('cityId') or (city_data.get('cityId') if isinstance(city_data, dict) else None)
            target_city = city_reference(city)['name'].removesuffix('市')
            location_names = {str(response_city).removesuffix('市')}
            if response.get('location_mode') == 'coordinates':
                location_names.add(str(city_data.get('secondaryname', '')).removesuffix('市'))
            wrong_city_id = (response.get('location_mode') != 'coordinates' and city_id is not None
                             and response_city_id is not None and str(response_city_id) != city_id)
            if (not isinstance(stamp, str) or stamp not in days or stamp < today.isoformat()
                    or not isinstance(label, str) or not label.strip()
                    or wrong_city_id or target_city not in location_names):
                continue
            low = row.get('temp_min', row.get('low', row.get('tempMin', row.get('tempNight', row.get('nighttemp', row.get('nightTemp'))))))
            high = row.get('temp_max', row.get('high', row.get('tempMax', row.get('tempDay', row.get('daytemp', row.get('dayTemp'))))))
            try:
                low, high = float(str(low).replace('℃', '').replace('°C', '')), float(str(high).replace('℃', '').replace('°C', ''))
            except (ValueError, TypeError):
                continue
            if not all(type(value) in (int, float) and math.isfinite(value) for value in (low, high)) or not -90 <= low <= high <= 65:
                continue
            wind_values = []
            for key in ('wind_speed', 'windSpeedDay', 'windSpeedNight'):
                try:
                    wind = float(row[key]) if row.get(key) is not None else None
                except (ValueError, TypeError):
                    wind = None
                if wind is not None and math.isfinite(wind) and 0 <= wind <= 100:
                    wind_values.append(wind)
            wind_kmh = round(max(wind_values)*3.6, 2) if wind_values else None
            pop = row.get('pop')
            try:
                pop = float(pop) if pop is not None else None
            except (ValueError, TypeError):
                pop = None
            updated = None
            if row.get('updatetime'):
                try:
                    updated = datetime.fromisoformat(row['updatetime'])
                    if updated.tzinfo is None:
                        updated = updated.replace(tzinfo=ZoneInfo('Asia/Shanghai'))
                    updated = updated.isoformat()
                except (ValueError, TypeError):
                    updated = None
            days[stamp] = dict(label=label[:60], low=low, high=high,
                               rain=pop if pop is not None and 0 <= pop <= 100 else None, wind_kmh=wind_kmh,
                               source_updated_at=updated, source_location=city_data,
                               source='weather_mcp', data_type='forecast')
    return sum(row['source'] == 'weather_mcp' for row in days.values())
