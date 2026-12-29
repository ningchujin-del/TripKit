"""城际交通 + 行程编排 + 路段刷新 + 路线优化"""
from app.agents.contract import AgentExecutionError
from app.agents.services.itinerary_scheduling import ItineraryScheduler
from app.agents.services.travel_react import Capability, TaskPhase, TravelSpecialist


class ItineraryAgent(TravelSpecialist):
    agent = 'itinerary'

    def intercity(self, transport):
        def hydrate(state, memory, runtime):
            from app.agents.services.observations import evidence_is_current
            from app.agents.tools.travel_transport import rail_query_key

            rail = memory.get('rail') or {}
            key = rail_query_key(state['requirements'])
            if rail.get('scope') == list(key) and evidence_is_current(
                    (rail.get('plan') or {}).get('fetched_at'), runtime.execution_limits.route_quote_ttl_seconds):
                return {'rail_memory_plan': rail['plan']}, ['rail_12306.ticket_receipt']
            return {}, []

        return self.bind('intercity', TaskPhase({'transport': Capability(transport, 'transport',
            ('rail_12306', 'amap_metro'), writes=('rail_plan',))}, lambda state, used: None if used else 'transport',
            ('destination',), hydrate, inputs=('task', 'requirement_analysis', 'context_handoff', 'knowledge',
                'transport', 'rail_plan', 'itinerary', 'review', 'event_monitor', 'weather_analysis'), memory_keys=('rail',)))

    def schedule(self, itinerary, route, optimize):
        async def estimate(state, runtime):
            return await route(state, runtime, estimates_only=True)

        def choose(state, used):
            for name in ('itinerary', 'route_transport_initial', 'route_optimizer'):
                if name not in used:
                    return name
            if 'route_transport' in used:
                return None
            initial = next((row for row in reversed(list(state.get('node_records', {}).values()))
                            if row['node'] == 'route_transport_initial'), {})
            evidence = (initial.get('decision') or {}).get('evidence', [])
            if any(item.get('code') == 'node_timeout' for item in evidence):
                return 'route.estimate' if 'route.estimate' not in used else None
            return 'route_transport'

        def hydrate(state, memory, runtime):
            route_snapshot = memory.get('routes') or {}
            if (not state.get('transport_plan') and route_snapshot
                    and route_snapshot['city'] == state['requirements']['destination']):
                return {'transport_plan': route_snapshot['snapshot']}, ['transport_plan.legs']
            if state.get('itinerary', {}).get('days') and (state.get('itinerary_change') or {}).get('replan_days'):
                return {}, ['itinerary.locked_days', 'transport_plan.legs']
            return {}, []

        route_writes = ('itinerary', 'itinerary_route_observations')
        return self.bind('schedule', TaskPhase({
            'itinerary': Capability(itinerary, 'itinerary', ('amap_metro',), writes=('accommodation', 'itinerary_route_observations')),
            'route_transport_initial': Capability(route, 'transport_plan', ('amap_metro',), writes=route_writes),
            'route_optimizer': Capability(optimize, 'route_optimization', writes=('itinerary',)),
            'route_transport': Capability(route, 'transport_plan', ('amap_metro',), writes=route_writes),
            'route.estimate': Capability(estimate, 'transport_plan', node='route_transport', alternative=True, writes=route_writes),
        }, choose, ('destination', 'transport', 'accommodation', 'weather'), hydrate,
            inputs=('knowledge', 'itinerary', 'transport_plan', 'itinerary_route_observations', 'route_optimization', 'review', 'food'),
            memory_keys=('routes',)))

    def intake(self):
        async def schedule(state, runtime):
            supplied = state.get('itinerary_options') or {}
            options = {key: supplied[key] for key in ('existing_itinerary', 'replan_days', 'add_attraction_ids',
                'add_attraction_names', 'remove_attraction_ids', 'remove_attraction_names', 'transport_mode',
                'transfer_minutes') if key in supplied}
            try:
                result = await ItineraryScheduler(runtime.model).execute({
                    'travel_requirements': state['travel_requirements'], 'destination_info': state['destination_info'],
                    'user_input': state.get('user_input', ''), 'weather_context': state.get('weather_context', {}), **options})
            except (AgentExecutionError, ValueError) as exc:
                message = str(exc) if isinstance(exc, AgentExecutionError) else '行程规划输入无效'
                return {'itinerary_plan': {}, 'execution_status': 'failed', 'errors': [{'agent': 'Itinerary', 'message': message}]}
            return {'itinerary_plan': result.model_dump(mode='json'), 'execution_status': 'completed'}

        return self.bind('intake_schedule', TaskPhase({'itinerary.plan': Capability(schedule, 'itinerary_plan', node='itinerary',
            writes=('execution_status', 'errors'))},
            lambda state, used: None if used else 'itinerary.plan', ('destination_info', 'travel_requirements'),
            inputs=('user_input', 'weather_context', 'itinerary_options')))
