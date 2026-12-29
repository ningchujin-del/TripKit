"""住宿 + 餐饮 + 预算"""
from app.agents.services.travel_react import Capability, TaskPhase, TravelSpecialist


def _valid_meal_coverage(task, result):
    rows = result.get('daily_meals')
    if not isinstance(rows, list) or len(rows) != len(task.trip_dates)*3:
        return False
    expected = {(stamp, meal) for stamp in task.trip_dates for meal in ('breakfast', 'lunch', 'dinner')}
    for row in rows:
        if not isinstance(row, dict) or (row.get('date'), row.get('meal_type')) not in expected:
            return False
        if (row.get('query_status') == 'available' and not row.get('restaurant_id')
                or row.get('query_status') != 'available' and not row.get('reason_code')):
            return False
        expected.remove((row['date'], row['meal_type']))
    return not expected


class TripServicesAgent(TravelSpecialist):
    agent = 'trip_services'

    def lodging(self, handler):
        def hydrate(state, memory, runtime):
            from app.agents.tools.hotel_tools import hotel_cache_key, valid_hotel_search

            snapshot = memory.get('hotel_search')
            req = state['requirements']
            if (not snapshot or snapshot.get('scope') != list(hotel_cache_key(req))
                    or not valid_hotel_search(snapshot.get('report'), req, runtime.execution_limits.hotel_quote_ttl_seconds)):
                return {}, []
            return {'hotel_memory_search': snapshot['report']}, [row['id'] for row in snapshot['report']['hotels']]

        return self.bind('lodging', TaskPhase({'accommodation': Capability(handler, 'accommodation',
            ('meituan_hotel', 'amap_metro'))}, lambda state, used: None if used else 'accommodation',
            ('destination',), hydrate, inputs=('knowledge', 'accommodation'), memory_keys=('hotel_search',)))

    def meals_and_budget(self, ledger):
        from datetime import UTC, datetime
        from app.agents.nodes.food_node import _fresh, _meal_scopes, food
        async def primary(state, runtime):
            update = {'dining_progress': {}, **await food(state, runtime, lookup_pass='primary')}
            if update['dining_progress'].get('fallback_needed'):
                update.pop('degraded_fields', None)
            return update

        async def fallback(state, runtime):
            return await food(state, runtime, lookup_pass='fallback')

        def choose(state, used):
            if not used:
                return 'dining.nearby'
            if 'dining.landmark' not in used and (state.get('dining_progress') or {}).get('fallback_needed'):
                return 'dining.landmark'
            return 'budget' if 'budget' not in used else None

        def hydrate(state, memory, runtime):
            food_snapshot = memory.get('food')
            if ('food' not in state and food_snapshot
                    and food_snapshot['city'] == state['requirements']['destination']):
                snapshot = food_snapshot['snapshot']
                policy = runtime.food_policy
                now = datetime.now(UTC)
                scopes = {(scope['date'], scope['meal_type']): {**scope, 'anchors': list(anchors),
                           'radius_m': policy.search_radius_m}
                          for scope, anchors, reason in _meal_scopes(state) if not reason}
                meals = [row for row in snapshot['daily_meals'] if row.get('scope') == scopes.get((row['date'], row['meal_type']))
                         and _fresh(row, policy, now)]
                if meals:
                    return {'food': {**snapshot, 'daily_meals': meals}}, [row['restaurant_id'] for row in meals]
            return {}, []

        return self.bind('meals_and_budget', TaskPhase({
            'dining.nearby': Capability(primary, 'food', ('travel_food',), node='food', validate=_valid_meal_coverage,
                                        writes=('dining_progress',)),
            'dining.landmark': Capability(fallback, 'food', ('travel_food',), node='food', alternative=True,
                                          validate=_valid_meal_coverage, writes=('dining_progress',)),
            'budget': Capability(ledger, 'budget_plan', writes=('budget',)),
        }, choose, ('itinerary', 'transport_plan'), hydrate,
            inputs=('destination', 'transport', 'accommodation', 'food', 'knowledge'), memory_keys=('food',)))
