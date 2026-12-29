"""基于 LangChain 的类型化智能体共用的执行契约。"""
import logging
from pathlib import Path
from time import perf_counter
from collections.abc import Awaitable, Callable
from typing import TYPE_CHECKING, Any, Generic, Protocol, TypeVar
from pydantic import BaseModel
from app.agents.services.model_adapter import StructuredModelAdapter

if TYPE_CHECKING:
    from app.agents.tools.tool_registry import ToolRegistry
    from app.agents.tools.travel_event_tools import TravelEventTools
    from app.core.agent_policy import ExecutionPolicy, FoodPolicy, RoutePolicy

InputT = TypeVar('InputT', bound=BaseModel)
OutputT = TypeVar('OutputT', bound=BaseModel)
logger = logging.getLogger(__name__)
PROMPT_DIR = Path(__file__).resolve().parent / 'prompts'


class RuntimeProtocol(Protocol):
    """旅行子图需要的运行能力，与具体编排和持久化实现解耦。"""

    model: StructuredModelAdapter
    tools: 'ToolRegistry'
    execution_limits: 'ExecutionPolicy'
    routing_policy: 'RoutePolicy'
    food_policy: 'FoodPolicy'
    event_tool: 'TravelEventTools | None'
    supplement_knowledge: Callable[[dict, dict], Awaitable[dict]] | None

    def node(self, name: str, function: Callable[..., Awaitable[dict]]) -> Callable[[dict], Awaitable[dict]]: ...

    async def emit(self, event: str, payload: dict) -> None: ...

    def remaining(self) -> float | None: ...

    def evidence_reusable(self, name: str, state: dict) -> bool: ...

    def degraded_update(self, name: str, state: dict) -> dict | None: ...


class AgentExecutionError(RuntimeError):
    def __init__(self, agent_name: str, message: str, *, code: str | None = None, retry_exhausted=False):
        self.agent_name = agent_name
        self.code = code
        self.retry_exhausted = retry_exhausted
        super().__init__(message)


class Agent(Generic[InputT, OutputT]):
    name: str
    responsibility: str
    input_schema: type[InputT]
    output_schema: type[OutputT]
    prompt_file: str

    def __init__(self, llm: StructuredModelAdapter):
        self.llm = llm

    def prompt(self) -> str:
        path = PROMPT_DIR / self.prompt_file
        try:
            return path.read_text(encoding='utf-8')
        except OSError:
            logger.exception('Agent prompt is unavailable: agent=%s', self.name)
            raise AgentExecutionError(self.name, 'Agent 提示词文件不可用', code='prompt_unavailable') from None

    async def execute(self, payload: dict[str, Any]) -> OutputT:
        started = perf_counter()
        try:
            validated = self.input_schema.model_validate(payload)
            result = await self.llm.structured(self.name, self.prompt(), validated.model_dump(mode='json'), self.output_schema)
            if not isinstance(result, self.output_schema):
                result = self.output_schema.model_validate(result)
            logger.info('Agent completed: agent=%s duration_ms=%d',
                        self.name, round((perf_counter()-started)*1000))
            return result
        except AgentExecutionError:
            raise
        except Exception as exc:
            code = getattr(exc, 'code', None) or type(exc).__name__
            logger.warning('Agent failed: agent=%s error_type=%s error_code=%s', self.name, type(exc).__name__, code, exc_info=True)
            from app.agents.services.presentation import public_text
            message = public_text(str(exc), '当前规划步骤暂时无法完成，已有资料已保留。') if getattr(exc, 'code', None) else '当前规划步骤暂时无法完成，已有资料已保留。'
            raise AgentExecutionError(self.name, message, code=code,
                                      retry_exhausted=getattr(exc, 'retry_exhausted', False)) from exc
