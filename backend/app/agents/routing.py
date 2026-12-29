SPECIALISTS = {'destination', 'transport', 'weather', 'accommodation', 'food', 'budget', 'itinerary', 'route_optimizer', 'route_transport'}
DEPENDENTS = {'destination': {'transport', 'accommodation', 'food', 'budget', 'itinerary'},
              'transport': {'budget', 'itinerary'}, 'weather': {'itinerary'},
              'accommodation': {'budget', 'itinerary'}, 'food': {'budget', 'itinerary'},
              'budget': set(), 'itinerary': {'route_transport', 'route_optimizer', 'food', 'budget'},
              'route_optimizer': {'route_transport'}, 'route_transport': {'food', 'budget'}}
REQUIREMENT_IMPACTS = {
    'days': {'transport', 'weather', 'accommodation', 'food', 'itinerary', 'budget'},
    'departure': {'transport', 'weather', 'accommodation', 'food', 'itinerary', 'budget'},
    'people': {'weather', 'accommodation', 'food', 'itinerary', 'budget'},
    'origin': {'transport'}, 'budget': {'budget'}, 'interests': {'destination'},
    'pace': {'itinerary'}, 'notes': {'itinerary'}, 'travel_type': {'itinerary'},
    'accommodation_preference': {'accommodation'}, 'transport_preference': {'transport'},
    'food_preference': {'food'}, 'dietary_constraints': {'food'},
}


def repair_closure(nodes):
    selected = set(nodes) & SPECIALISTS
    # 预算问题可能需要修改行程。
    # 路线优化后的预算刷新只重算费用，保留已优化的行程。
    if 'budget' in selected:
        selected.add('itinerary')
    pending = list(selected)
    while pending:
        for dependent in DEPENDENTS[pending.pop()]:
            if dependent not in selected:
                selected.add(dependent)
                pending.append(dependent)
    return sorted(selected)


def planner_route(state):
    if state['decision'] == 'monitor':
        return 'weather_refresh'
    if state['decision'] == 'write':
        return 'writer'
    if state['decision'] == 'plan':
        return 'knowledge'
    if state['decision'] == 'repair':
        # 重新进入各节点的并行阶段。
        # 未受影响的节点发出 node_cached 事件，只有处在修复范围内的节点执行新任务。
        if 'destination' in state.get('repair_nodes', []):
            return 'knowledge'
        return ['destination','weather']
    return 'writer'


def critic_route(state):
    """只有审核通过的行程才能进入成稿阶段。"""
    review = state.get('review') or {}
    return 'repair' if not review.get('passed', False) or any(
        row.get('severity') == 'error' for row in review.get('issues', [])) else 'write'


def event_route(state):
    return 'repair' if state.get('event_monitor', {}).get('needs_replan') else 'review'
