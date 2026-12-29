"""命令行需求收集，复用网页的主智能体解析和旅行子图。"""
from langgraph.graph import END, START, StateGraph

from app.agents.contract import AgentExecutionError
from app.agents.agents.destination_agent import DestinationAgent
from app.agents.agents.itinerary_agent import ItineraryAgent
from app.agents.llm.manager import LLMManager
from app.agents.agents.travel_master_agent import travel_master
from app.agents.nodes.requirement_node import prepare, requirements_node
from app.agents.provider import AgentError
from app.agents.runtime import GraphRuntime
from app.agents.state import TravelState
from app.core.config import settings


def build_intake_graph(llm_manager, destination_tools=None):
    async def quiet_emit(event, payload):
        pass

    config = getattr(llm_manager, 'config', settings)
    runtime = GraphRuntime(llm_manager, None, quiet_emit, node_timeout=config.agent_node_timeout_seconds,
                           routing_policy=config.agent_route_policy, expense_policy=config.agent_cost_policy,
                           execution_limits=config.agent_execution_policy)
    graph = StateGraph(TravelState)

    def execution_node(invoke, name):
        async def execute(state):
            try:
                return await invoke(state)
            except (AgentError, AgentExecutionError, ValueError) as exc:
                return {'execution_status': 'failed', 'errors': [{'agent': name, 'message': str(exc)}]}
        return execute

    async def run_requirement(state, runtime):
        result = await requirements_node(state, runtime)
        return {**result, 'execution_status': 'needs_clarification' if result['travel_requirements']['need_clarification']
                else 'destination_research' if destination_tools else 'completed'}

    graph.add_node('travel_master', execution_node(runtime.node('travel_master', travel_master), 'travel_master'))
    graph.add_node('requirement_agent', execution_node(runtime.node('requirement', run_requirement), 'requirement'))
    graph.add_edge(START, 'travel_master')
    graph.add_conditional_edges('travel_master', lambda state: END if state.get('execution_status') == 'failed'
                                else 'requirement_agent', ['requirement_agent', END])
    if destination_tools:
        graph.add_node('prepare', execution_node(lambda state: prepare(state, runtime), 'prepare'))
        graph.add_node('destination_agent', execution_node(DestinationAgent(runtime).intake(destination_tools), 'Destination'))
        graph.add_node('itinerary_agent', execution_node(ItineraryAgent(runtime).intake(), 'Itinerary'))
        graph.add_conditional_edges('requirement_agent', lambda state: 'prepare'
                                    if state.get('execution_status') == 'destination_research' else END, ['prepare', END])
        graph.add_conditional_edges('prepare', lambda state: END if state.get('execution_status') == 'failed'
                                    else 'destination_agent', ['destination_agent', END])
        graph.add_conditional_edges('destination_agent', lambda state: 'itinerary_agent'
                                    if state.get('execution_status') == 'itinerary_planning' else END, ['itinerary_agent', END])
        graph.add_edge('itinerary_agent', END)
    else:
        graph.add_edge('requirement_agent', END)
    return graph.compile()


async def run_intake(user_input: str, user_profile: dict | None = None,
                     previous_requirements: dict | None = None,
                     memory_context: dict | None = None, llm_manager=None,
                     destination_tools=None, itinerary_options: dict | None = None,
                     weather_context: dict | None = None):
    """自然语言需求收集流程的便捷入口。"""
    manager = llm_manager or LLMManager()
    result = await build_intake_graph(manager, destination_tools=destination_tools).ainvoke({
        'user_input': user_input,
        'user_profile': user_profile or {},
        'previous_requirements': previous_requirements or {},
        'memory_context': memory_context or {},
        'itinerary_options': itinerary_options or {},
        'weather_context': weather_context or {},
        'execution_status': 'started',
        'errors': [],
    }, {'recursion_limit': 64})
    # 保留命令行调用者使用的既有输出字段。
    private = {'requirements', 'requirement_analysis', 'context_handoff', 'travel_tasks', 'specialist_decisions'}
    return {key: value for key, value in result.items() if key not in private}
