"""查询真实天气资料并通过确定性规则评估风险。"""
from datetime import UTC, date, datetime, timedelta
import math
from pathlib import Path
from app.agents.schemas.weather import WeatherAnalysis, DailyWeatherAdvice, WeatherRisk
from app.agents.services.observations import record_tool
from app.core.agent_policy import execution_policy


def finite_number(value, minimum, maximum):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value) if math.isfinite(value) and minimum <= value <= maximum else None


def aware_time(value):
    try:
        value = datetime.fromisoformat(value.replace('Z', '+00:00')) if isinstance(value, str) else value
        return value if isinstance(value, datetime) and value.tzinfo is not None else None
    except ValueError:
        return None


class DestinationWeather:
    name = 'Weather'
    responsibility = '查询日期匹配的天气资料，并用程序判断天气风险与景点适游性。'
    prompt_file = 'weather_analysis.txt'
    output_schema = WeatherAnalysis

    def __init__(self, tool):
        self.tool = tool

    @classmethod
    def prompt(cls):
        return (Path(__file__).resolve().parents[1] / 'prompts' / cls.prompt_file).read_text(encoding='utf-8')

    async def execute(self, requirements, attractions=()):
        now = datetime.now(UTC)
        try:
            raw = await self.tool.query(requirements)
        except Exception as exc:
            raw = {'status': 'unavailable', 'source': 'unknown', 'days': {},
                   'notice': '天气查询失败，未生成天气数据。',
                   'error_code': 'timeout' if isinstance(exc, TimeoutError) else 'query_failed'}
        # 只向下游智能体传递日期明确且在有效物理范围内的数据。
        start = date.fromisoformat(str(requirements['departure']))
        days = {}
        for offset in range(requirements['days']):
            stamp = (start + timedelta(days=offset)).isoformat()
            row = (raw.get('days') or {}).get(stamp) or {}
            kind = row.get('data_type', raw.get('data_type', 'forecast'))
            updated = aware_time(row.get('source_updated_at', raw.get('source_updated_at')))
            fetched = aware_time(raw.get('fetched_at'))
            low, high = finite_number(row.get('low'), -90, 65), finite_number(row.get('high'), -90, 65)
            fresh = all(value is None or now-timedelta(seconds=execution_policy.get().weather_ttl_seconds) <= value <= now+timedelta(minutes=5)
                        for value in (updated, fetched))
            usable = kind == 'forecast' and fresh and low is not None and high is not None and low <= high
            days[stamp] = {**row, 'label': str(row.get('label') or '暂无预报') if usable else '暂无预报',
                'low': low if usable else None, 'high': high if usable else None,
                'rain': finite_number(row.get('rain'), 0, 100) if usable else None,
                'wind_kmh': finite_number(row.get('wind_kmh'), 0, 500) if usable else None,
                'source': (row.get('source') or raw.get('source') or 'unknown') if usable else 'unknown',
                'data_type': 'forecast' if usable else 'unknown',
                'source_updated_at': updated.isoformat() if updated else None}
        count = sum(row['data_type'] == 'forecast' for row in days.values())
        result = {**raw, 'days': days, 'fetched_at': raw.get('fetched_at') or now.isoformat(),
                  'status': 'available' if count == len(days) else 'partial' if count else 'unavailable',
                  'source': raw.get('source') or 'unknown',
                  'notice': raw.get('notice') or '预报可能变化；未覆盖日期保持未知。'}
        analysis = self.analyze(result, attractions, now=now)
        result['analysis'] = analysis.model_dump(mode='json')
        result['data_type'] = 'forecast' if count else 'unknown'
        record_tool('weather.forecast', result['status'], source=result['source'],
                    fetched_at=raw.get('fetched_at'), code=raw.get('error_code'),
                    references=[stamp for stamp, row in days.items() if row['data_type'] == 'forecast'])
        return result

    @staticmethod
    def analyze(weather, attractions=(), *, now=None):
        now = now or datetime.now(UTC)
        policy = execution_policy.get().weather_risk
        days, suitability = [], []
        for stamp, raw in (weather.get('days') or {}).items():
            risks = []
            kind = raw.get('data_type', 'unknown')
            label = str(raw.get('label') or '')
            high, low = raw.get('high'), raw.get('low')
            wind, rain = raw.get('wind_kmh'), raw.get('rain')
            if kind == 'forecast':
                if '雷' in label or 'storm' in label.lower():
                    risks.append(WeatherRisk(code='thunderstorm', severity='severe', reason='预报包含雷暴，避免户外暴露活动。'))
                elif any(word in label for word in ('暴雨', '大雨')):
                    risks.append(WeatherRisk(code='rain', severity='severe', reason='预报包含大雨/暴雨，建议改为可核实的室内活动。'))
                elif (rain is not None and rain >= policy.rain_probability) or '雨' in label:
                    risks.append(WeatherRisk(code='rain', severity='advisory', reason='预报有雨或降雨概率较高，优先选择有遮蔽的活动。'))
                if high is not None and high >= policy.heat_advisory:
                    risks.append(WeatherRisk(code='heat', severity='severe' if high >= policy.heat_severe else 'advisory', reason=f'预报最高气温 {high:g}℃，应减少高温时段户外暴露。'))
                if low is not None and low <= policy.cold_advisory:
                    risks.append(WeatherRisk(code='cold', severity='severe' if low <= policy.cold_severe else 'advisory', reason=f'预报最低气温 {low:g}℃，注意保暖及结冰风险。'))
                if wind is not None and wind >= policy.wind_advisory:
                    risks.append(WeatherRisk(code='wind', severity='severe' if wind >= policy.wind_severe else 'advisory', reason=f'预报最大风速 {wind:g} km/h，注意临水、高处和户外活动风险。'))
            updated = raw.get('source_updated_at')
            try:
                source_updated_at = datetime.fromisoformat(updated.replace('Z', '+00:00')) if isinstance(updated, str) else updated
                if source_updated_at is not None and source_updated_at.tzinfo is None:
                    source_updated_at = None
            except (TypeError, ValueError):
                source_updated_at = None
            days.append(DailyWeatherAdvice(date=stamp, data_type=kind, source=raw.get('source', weather.get('source', 'unknown')),
                fetched_at=aware_time(weather.get('fetched_at')) or now, source_updated_at=source_updated_at, risks=risks,
                activity_preference='indoor' if risks else 'outdoor' if kind == 'forecast' else 'unknown',
                notice='基于预报计算的规划建议，不是官方预警；室内也不代表景区必然开放。' if kind == 'forecast' else '无可用日期预报，不能保证天气适宜。'))
            for attraction in attractions:
                ident = str(attraction.get('id') or attraction.get('attraction_id'))
                known = attraction.get('indoor_known') is True
                indoor = attraction.get('indoor') if known else None
                severe = any(risk.severity == 'severe' for risk in risks)
                status = 'unknown' if kind != 'forecast' or indoor is None else (
                    'avoid' if severe and not indoor else 'prefer_alternative' if risks and not indoor else 'suitable_with_caution')
                suitability.append({'date': stamp, 'attraction_id': ident, 'suitability': status,
                    'reason': '室内外属性或天气未核实，不能作确定适游判断。' if status == 'unknown' else
                        '结合已核实的室内外属性与日期预报进行规划；仍需核实开放状态。'})
        return WeatherAnalysis(days=days, attraction_suitability=suitability)
