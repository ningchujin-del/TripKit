"""LangChain 管理器和现有模型服务共用的结构化调用接口。"""
import asyncio
from time import monotonic, perf_counter
from contextvars import ContextVar
from pydantic import BaseModel

current_model_calls = ContextVar('agent_model_calls', default=None)
current_repair_context = ContextVar('agent_repair_context', default=None)
current_deadline = ContextVar('agent_deadline', default=None)
current_node_deadline = ContextVar('agent_node_deadline', default=None)
current_external_reserve = ContextVar('agent_external_reserve', default=15.0)
current_timings = ContextVar('agent_timings', default=None)
current_task_memory = ContextVar('agent_task_memory', default=None)


def record_elapsed(name, started, timings=None):
    metrics = current_timings.get() if timings is None else timings
    if metrics is not None:
        metrics[name] = metrics.get(name, 0) + round((perf_counter() - started) * 1000)


def deadline_remaining():
    """返回当前节点和整次运行中更紧的剩余预算。"""
    deadlines = [value for value in (current_deadline.get(), current_node_deadline.get())
                 if value is not None]
    return None if not deadlines else max(0.0, min(deadlines) - monotonic())


def ensure_external_budget(reserve_seconds=None):
    reserve_seconds = current_external_reserve.get() if reserve_seconds is None else reserve_seconds
    global_deadline = current_deadline.get()
    node_deadline = current_node_deadline.get()
    now = monotonic()
    global_remaining = None if global_deadline is None else max(0.0, global_deadline-now)
    node_remaining = None if node_deadline is None else max(0.0, node_deadline-now)
    if global_remaining is not None and global_remaining <= reserve_seconds:
        raise TimeoutError('全局截止时间临近，停止新的模型或 MCP 请求')
    global_budget = None if global_remaining is None else global_remaining-reserve_seconds
    # 节点局部截止稍早返回，让 Agent 捕获 TimeoutError 并运行已有的
    # 确定性恢复；若等外层 asyncio.timeout 先取消，恢复代码无法执行。
    node_budget = None if node_remaining is None else node_remaining-3.0
    if node_budget is not None and node_budget <= 0:
        raise TimeoutError('节点预算将尽，停止外部请求并尝试本地恢复')
    budgets = [value for value in (global_budget, node_budget) if value is not None]
    return None if not budgets else max(0.05, min(budgets))


class StructuredModelAdapter:
    """统一接收任务名、提示词、字典上下文及输出结构。"""

    def __init__(self, model):
        self.model = model

    @classmethod
    def wrap(cls, model):
        return model if isinstance(model, cls) else cls(model)

    async def structured(self, agent, instructions, context, schema):
        if (memory := current_task_memory.get()) and isinstance(context, dict) and agent != 'Reflection':
            context = {**context, 'task_memory': memory}
            instructions += '\ntask_memory 只提供当前任务的上下文与已保存偏好。以当前请求和经核验的证据为准；不能把旧输入或偏好当作本轮已确认事实。'
        if agent != 'Reflection' and (repair := current_repair_context.get()):
            context = {**context, 'self_reflection': repair}
            instructions += '\nself_reflection 是执行层提供的修正计划。结合原始证据落实具体修正，重新检查失败项；不得复用同一失败方案，不得改变用户硬约束或编造数据。'
        calls = current_model_calls.get()
        if calls is not None:
            calls.append(agent)
        budget = ensure_external_budget()
        started = perf_counter()
        try:
            async with asyncio.timeout(budget):
                result = await self.model.structured(agent, instructions, context, schema)
        finally:
            record_elapsed('model_ms', started)
        return result.model_dump(mode='json') if isinstance(result, BaseModel) else result

    @property
    def supports_tool_calling(self):
        return callable(getattr(self.model, 'tool_calling', None))

    async def tool_calling(self, agent, instructions, context, tools, messages=None):
        """按明确选择的原生工具调用协议转发请求。"""
        method = getattr(self.model, 'tool_calling', None)
        if method is None:
            raise TypeError('当前模型适配器未声明标准 tool_calls 能力')
        calls = current_model_calls.get()
        if calls is not None:
            calls.append(agent)
        started = perf_counter()
        try:
            return await method(agent, instructions, context, tools, messages=messages)
        finally:
            record_elapsed('model_ms', started)
