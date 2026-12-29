from pathlib import Path
from app.agents.provider import AgentError
from app.agents.state import TransportResult
from .shared import context
from app.agents.tools.travel_transport import transport_evidence
from app.agents.services.observations import record_tool
from app.agents.services.travel_windows import intercity_plan
from app.core.agent_policy import cost_policy, route_policy


PROMPT = (Path(__file__).resolve().parents[1]/'prompts'/'transport_summary_v1.txt').read_text(encoding='utf-8')


async def transport(state, runtime):
    cache = runtime.__dict__.setdefault('transport_queries', {})
    remembered = state.get('rail_memory_plan')
    if remembered:
        sources, train_plan = await transport_evidence(runtime.mcp, state['requirements'], state['destination'], cache,
                                                       remembered=remembered)
    else:
        sources, train_plan = await transport_evidence(runtime.mcp, state['requirements'], state['destination'], cache)
    if train_plan:
        record_tool('rail_12306', train_plan['status'], source=train_plan.get('source'),
                    fetched_at=train_plan.get('fetched_at'), code=train_plan.get('error_code'),
                    references=[row['train_code'] for row in train_plan.get('options', [])])
    data = context(state, 'destination', 'itinerary')
    data.pop('tourism_knowledge', None)
    data['destination'] = {'attractions': [
        {key: row.get(key) for key in ('name', 'address', 'district', 'business_area', 'area')}
        for row in state['destination']['attractions']
    ]}
    data['mcp_sources'] = sources
    degraded = []
    try:
        result = await runtime.model.structured('Transport', PROMPT, data, TransportResult)
    except (AgentError, TimeoutError, ValueError):
        result = {'mode': '市内交通方式待核实', 'advice': ['保留查询回执，市内换乘与导航请按实际路段核实。'],
                  'route_constraints': []}
        degraded.append('交通建议暂不可用，已保留实际查询回执')
    day_rate = cost_policy.get().local_transit_day_cny
    result.update(transfer_minutes=route_policy.get().fallback_transfer_minutes, daily_cny=day_rate,
                  daily_cny_source='planning_estimate' if day_rate is not None else 'unknown')
    if sources:
        compact_sources = {}
        for name, report_data in sources.items():
            compact_sources[name] = {key: value for key, value in report_data.items()
                                     if key not in ('responses', 'tools', 'hotels')}
            compact_sources[name]['responses'] = [
                {key: row.get(key) for key in ('tool', 'text', 'arguments') if row.get(key) is not None}
                for row in report_data.get('responses', [])[:2]]
        result['mcp_sources'] = compact_sources
        result['rail_plan'] = train_plan
    result['intercity_plan'] = intercity_plan(state['requirements'], result.get('rail_plan'))
    return {'transport': result, 'rail_plan': result.get('rail_plan', {}), 'degraded_fields': degraded}

