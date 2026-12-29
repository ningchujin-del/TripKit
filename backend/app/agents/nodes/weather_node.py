from app.agents.services.destination_weather import DestinationWeather


async def weather(state, runtime):
    result = await DestinationWeather(runtime.weather).execute(state['requirements'])
    fields = ['部分日期的天气预报待核实'] if result['status'] != 'available' else []
    return {'weather': result, 'weather_analysis': result['analysis'], 'degraded_fields': fields}
