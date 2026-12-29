"""路线优化智能体入口，路线算法由可测试的确定性逻辑执行。"""
import logging
from pydantic import BaseModel, ConfigDict, Field
from app.agents.contract import AgentExecutionError
from app.agents.nodes.route_optimizer_node import _optimize_route_state
from app.agents.state import RouteOptimizationResult

logger = logging.getLogger(__name__)


class RouteOptimizerInput(BaseModel):
    model_config = ConfigDict(extra='allow')
    requirements: dict
    destination: dict
    itinerary: dict
    transport: dict = Field(default_factory=dict)
    transport_plan: dict = Field(default_factory=dict)


class RouteOptimizerOutput(BaseModel):
    """路线优化智能体返回的已校验状态更新。"""
    model_config = ConfigDict(extra='forbid')
    itinerary: dict
    route_optimization: RouteOptimizationResult


class RouteOptimization:
    """理解路线偏好，再运行 Dijkstra、旅行商问题求解和时间窗校验。"""
    name = 'RouteOptimizer'
    responsibility = '多目标优化已有每日景点顺序，遵守开放时间窗与每日舒适度限制。'
    prompt_file = 'route_optimization.txt'
    input_schema = RouteOptimizerInput
    output_schema = RouteOptimizerOutput

    def __init__(self, model):
        self.model = model

    async def execute(self, state: dict) -> dict:
        try:
            validated_state = dict(state)
            validated_state.setdefault('requirements', {})
            validated_state.setdefault('destination', {})
            validated_state.setdefault('itinerary', {})
            validated = RouteOptimizerInput.model_validate(validated_state)
            # 校验最低输入要求，同时保留可选的天气、上下文和无关的图状态。
            payload = dict(state)
            payload.update(validated.model_dump())
            result = await _optimize_route_state(payload, self.model)
            return RouteOptimizerOutput.model_validate(result).model_dump(mode='json')
        except AgentExecutionError:
            raise
        except Exception as exc:
            logger.warning('Route optimization failed: error_type=%s', type(exc).__name__, exc_info=True)
            raise AgentExecutionError(self.name, '路线优化失败，保留上游行程并要求复核',
                code=getattr(exc, 'code', None) or 'route_optimization_failed',
                retry_exhausted=getattr(exc, 'retry_exhausted', False)) from exc
