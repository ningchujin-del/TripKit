from langgraph.graph import END, START, StateGraph
from app.agents.contract import RuntimeProtocol
from app.agents.state import TravelState
from app.agents.routing import planner_route, critic_route, event_route
from app.agents.nodes.planner_node import planner
from app.agents.nodes.knowledge_node import finish_knowledge, knowledge, retrieve_knowledge
from app.agents.nodes.destination_node import destination
from app.agents.nodes.transport_node import transport
from app.agents.nodes.weather_node import weather
from app.agents.nodes.accommodation_node import accommodation
from app.agents.nodes.budget_node import budget
from app.agents.nodes.itinerary_node import itinerary
from app.agents.nodes.reviewer_node import reviewer
from app.agents.nodes.writer_node import writer
from app.agents.agents.travel_master_agent import approval, travel_master
from app.agents.nodes.requirement_node import clarification, prepare, requirement_route, requirements_node
from app.agents.nodes.food_node import food
from app.agents.nodes.route_optimizer_node import route_optimizer
from app.agents.nodes.route_transport_node import route_transport
from app.agents.nodes.event_monitor_node import event_monitor


def build_graph(runtime: RuntimeProtocol, checkpointer=None):
    """按已校验需求、专业任务、独立审核和成稿的依赖组织主图。"""
    from app.agents.agents.destination_agent import DestinationAgent
    from app.agents.agents.itinerary_agent import ItineraryAgent
    from app.agents.agents.trip_services_agent import TripServicesAgent

    graph = StateGraph(TravelState)
    destination_agent = DestinationAgent(runtime)
    itinerary_agent = ItineraryAgent(runtime)
    services = TripServicesAgent(runtime)
    for name, handler in {'travel_master': travel_master, 'requirement': requirements_node,
        'clarification': clarification, 'prepare': prepare, 'planner': planner,
        'reviewer': reviewer, 'approval': approval, 'writer': writer}.items():
        graph.add_node(name, runtime.node(name, handler))
    graph.add_node('destination_research', destination_agent.research(select=destination,
        retrieve=retrieve_knowledge, finish=finish_knowledge))
    graph.add_node('destination_forecast', destination_agent.forecast(weather))
    graph.add_node('itinerary_intercity', itinerary_agent.intercity(transport))
    graph.add_node('services_lodging', services.lodging(handler=accommodation))
    graph.add_node('itinerary_schedule', itinerary_agent.schedule(itinerary, route_transport, route_optimizer))
    graph.add_node('services_meals', services.meals_and_budget(ledger=budget))
    graph.add_node('destination_risks', destination_agent.risks(weather, event_monitor))
    graph.add_node('destination_refresh', destination_agent.risks(weather, event_monitor, refresh=True))

    def dispatch(state):
        if state['decision'] == 'monitor':
            return 'destination_refresh'
        if state['decision'] == 'write':
            return 'approval'
        return ['destination_research', 'destination_forecast']

    graph.add_edge(START, 'travel_master')
    graph.add_edge('travel_master', 'requirement')
    graph.add_conditional_edges('requirement', requirement_route, {'clarify': 'clarification', 'prepare': 'prepare'})
    graph.add_edge('clarification', 'requirement')
    graph.add_edge('prepare', 'planner')
    graph.add_conditional_edges('planner', dispatch,
        ['destination_research', 'destination_forecast', 'destination_refresh', 'approval'])
    graph.add_edge('destination_research', 'itinerary_intercity')
    graph.add_edge('destination_research', 'services_lodging')
    graph.add_edge(['itinerary_intercity', 'services_lodging', 'destination_forecast'], 'itinerary_schedule')
    graph.add_edge('itinerary_schedule', 'services_meals')
    graph.add_edge('services_meals', 'destination_risks')
    for node in ('destination_risks', 'destination_refresh'):
        graph.add_conditional_edges(node, event_route, {'repair': 'planner', 'review': 'reviewer'})
    graph.add_conditional_edges('reviewer', critic_route, {'write': 'approval', 'repair': 'planner'})
    graph.add_edge('approval', 'writer')
    graph.add_edge('writer', END)
    return graph.compile(checkpointer=checkpointer)


def build_legacy_graph(runtime, checkpointer=None):
    """使用发布前的节点和边恢复未带版本号的运行。"""
    graph = StateGraph(TravelState)
    for name, node in dict(travel_master=travel_master, requirement=requirements_node, clarification=clarification,
                           prepare=prepare, approval=approval, planner=planner, knowledge=knowledge,
                           destination=destination, transport=transport, weather=weather,
                           accommodation=accommodation, food=food, budget=budget,
                           itinerary=itinerary,
                           event_monitor=event_monitor, weather_refresh=weather,
                           reviewer=reviewer, writer=writer).items():
        graph.add_node(name, runtime.node(name, node))
    graph.add_edge(START, 'travel_master')
    graph.add_edge('travel_master', 'requirement')
    graph.add_conditional_edges('requirement', requirement_route, {'clarify':'clarification', 'prepare':'prepare'})
    graph.add_edge('clarification', 'requirement')
    graph.add_edge('prepare', 'planner')
    graph.add_conditional_edges('planner', planner_route, {'knowledge':'knowledge','destination':'destination',
        'weather':'weather','accommodation':'accommodation','food':'food','budget':'budget','itinerary':'itinerary',
        'writer':'approval','weather_refresh':'weather_refresh'})
    graph.add_edge('knowledge','destination')
    graph.add_edge('knowledge','weather')
    graph.add_edge('destination', 'transport')
    graph.add_edge('destination', 'accommodation')
    graph.add_edge(['transport', 'accommodation', 'weather'], 'itinerary')
    graph.add_node('route_refinement', build_route_subgraph(runtime))
    graph.add_edge('itinerary', 'route_refinement')
    graph.add_edge('route_refinement', 'food')
    graph.add_edge('food', 'budget')
    graph.add_edge('budget', 'event_monitor')
    graph.add_edge('weather_refresh', 'event_monitor')
    graph.add_conditional_edges('event_monitor', event_route, {'repair': 'planner', 'review': 'reviewer'})
    graph.add_conditional_edges('reviewer', critic_route, {'write': 'approval', 'repair': 'planner'})
    graph.add_edge('approval', 'writer')
    graph.add_edge('writer', END)
    return graph.compile(checkpointer=checkpointer)


def build_route_subgraph(runtime):
    """带检查点的路线细化流程，复用已有路线节点。

    预算在最终路线刷新后计算，使权威费用始终对应最终路线。优化前后分别查询一次路段。
    """
    graph = StateGraph(TravelState)
    for name, node in {'route_transport_initial': route_transport,
                       'route_optimizer': route_optimizer, 'route_transport': route_transport}.items():
        graph.add_node(name, runtime.node(name, node))
    graph.add_edge(START, 'route_transport_initial')
    graph.add_edge('route_transport_initial', 'route_optimizer')
    graph.add_edge('route_optimizer', 'route_transport')
    graph.add_edge('route_transport', END)
    return graph.compile()
