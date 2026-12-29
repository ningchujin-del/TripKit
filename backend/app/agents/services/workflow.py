"""统一程序调用入口，与生产 API 共用同一张图。"""
import asyncio
from langgraph.types import Command
from app.agents.graph import build_graph, build_legacy_graph
from app.agents.schemas.workflow import AgentOptions


class TravelAgentSystem:
    graph_version = 2

    def __init__(self, runtime, checkpointer):
        self.runtime = runtime
        self.checkpointer = checkpointer
        self.graph = build_graph(runtime, checkpointer=checkpointer)
        self._legacy_graph = None

    async def graph_for(self, thread_id):
        config = {'configurable': {'thread_id': thread_id}}
        checkpoint = await self.checkpointer.aget_tuple(config) if self.checkpointer else None
        if checkpoint:
            from app.agents.provider import AgentError
            values = checkpoint.checkpoint['channel_values']
            initial = values.get('__start__')
            saved_version = values.get('graph_version', initial.get('graph_version') if isinstance(initial, dict) else None)
            if saved_version == self.graph_version:
                return self.graph
            if saved_version is not None:
                raise AgentError('当前服务无法恢复此版本的旅行检查点', code='checkpoint_version_unsupported')
            if self._legacy_graph is None:
                self._legacy_graph = build_legacy_graph(self.runtime, checkpointer=self.checkpointer)
            return self._legacy_graph
        return self.graph

    async def invoke(self, payload, *, thread_id, resume_value=None, resume=False, timeout=None):
        if payload is not None:
            AgentOptions.model_validate(payload.get('agent_options') or {})
            payload = {**payload, 'graph_version': self.graph_version}
        command = Command(resume=resume_value) if resume_value is not None else None if resume else payload
        graph = await self.graph_for(thread_id) if payload is None else self.graph
        # 等待用户输入的时间不计入配置的执行时限。
        if getattr(self.runtime, 'deadline_at', None) is None and hasattr(self.runtime, 'begin_deadline'):
            self.runtime.begin_deadline()
        remaining = self.runtime.remaining() if hasattr(self.runtime, 'remaining') else None
        effective_timeout = min(timeout if timeout is not None else self.runtime.total_timeout, self.runtime.total_timeout,
                                remaining if remaining is not None else self.runtime.total_timeout)
        effective_timeout = max(.1, effective_timeout)
        async with asyncio.timeout(effective_timeout):
            return await graph.ainvoke(command, {'configurable': {'thread_id': thread_id},
                'recursion_limit': getattr(self.runtime, 'recursion_limit', 304)})


def summarize_execution(state):
    summary = {}
    for record in state.get('node_records', {}).values():
        name = record['node']
        totals = summary.setdefault(name, {'executions': 0, 'model_calls': 0, 'duration_ms': 0,
                                           'cached': 0, 'skipped': 0})
        if record['status'] == 'succeeded':
            totals['executions'] += 1
        elif record['status'] in ('cached', 'skipped'):
            totals[record['status']] += 1
        totals['model_calls'] += record.get('model_calls', 0)
        for metrics in record.get('context_metrics', []):
            totals['estimated_context_tokens_before'] = totals.get('estimated_context_tokens_before', 0)+metrics['estimated_input_before']
            totals['estimated_context_tokens_after'] = totals.get('estimated_context_tokens_after', 0)+metrics['estimated_input_after']
            totals['estimated_saved_tokens'] = totals.get('estimated_saved_tokens', 0)+metrics['estimated_saved_tokens']
            if metrics.get('provider_request_attempted'):
                totals['provider_request_attempts'] = totals.get('provider_request_attempts', 0)+1
            if metrics.get('provider_request_retry'):
                totals['provider_retries'] = totals.get('provider_retries', 0)+1
            if metrics.get('overflow_retry'):
                totals['context_overflow_retries'] = totals.get('context_overflow_retries', 0)+1
            if metrics.get('stages'):
                stage_totals = totals.setdefault('compaction_stages', {})
                for stage in metrics['stages']:
                    stage_totals[stage] = stage_totals.get(stage, 0)+1
            if metrics.get('provider_usage_source') == 'provider':
                totals['provider_usage_calls'] = totals.get('provider_usage_calls', 0)+1
                if metrics.get('provider_prompt_tokens') is not None:
                    totals['provider_prompt_tokens'] = totals.get('provider_prompt_tokens', 0)+metrics['provider_prompt_tokens']
                if metrics.get('provider_completion_tokens') is not None:
                    totals['provider_completion_tokens'] = totals.get('provider_completion_tokens', 0)+metrics['provider_completion_tokens']
        totals['duration_ms'] += record.get('duration_ms', 0)
        for name, milliseconds in record.get('timings', {}).items():
            totals[name] = totals.get(name, 0) + milliseconds
    return summary
