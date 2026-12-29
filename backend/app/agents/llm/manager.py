"""面向 OpenAI 兼容服务的 LangChain ChatOpenAI 适配器。"""
import asyncio
import logging
import json
from time import perf_counter
from typing import TypeVar
from urllib.parse import urlsplit, urlunsplit
from pydantic import BaseModel, ValidationError
from langchain_core.messages import HumanMessage, SystemMessage
from langchain_openai import ChatOpenAI
from openai import BadRequestError, APIStatusError, APITimeoutError, APIConnectionError
from app.core.config import settings
from app.agents.services.context_compaction import (
    ContextBudgetExceeded, encode, is_context_overflow, prepare_context, record_provider_usage,
)
from app.agents.services.model_adapter import ensure_external_budget, record_elapsed
logger = logging.getLogger(__name__)
T = TypeVar('T', bound=BaseModel)


class LLMConfigurationError(RuntimeError):
    code = 'model_not_configured'


class LLMCallError(RuntimeError):
    def __init__(self, message, *, code='model_unavailable', retry_exhausted=False):
        super().__init__(message)
        self.code = code
        self.retry_exhausted = retry_exhausted


class LLMManager:
    """根据配置创建 LangChain 模型，并提供带类型校验的异步调用。"""

    def __init__(self, config=settings, chat_model=None):
        self.config = config
        self._chat_model = chat_model

    def model(self):
        if self._chat_model is not None:
            return self._chat_model
        api_key = self.config.llm_api_key.get_secret_value()
        if not (api_key and self.config.llm_base_url and self.config.llm_model):
            raise LLMConfigurationError('规划服务暂不可用，请联系管理员完成服务配置后重试。')
        parts = urlsplit(self.config.llm_base_url.rstrip('/'))
        path = parts.path or '/v1'
        base_url = urlunsplit((parts.scheme, parts.netloc, path, parts.query, parts.fragment))
        self._chat_model = ChatOpenAI(
            model=self.config.llm_model,
            api_key=api_key,
            base_url=base_url,
            timeout=self.config.agent_node_timeout_seconds,
            max_retries=0,
            temperature=0,
            max_tokens=getattr(self.config, 'agent_context_output_reserve_tokens', 8192),
        )
        return self._chat_model

    async def structured(self, agent_name: str, system_prompt: str, context: dict, schema: type[T]) -> T:
        started = perf_counter()
        retry_started = None
        try:
            # 独立智能体与生产模型服务使用同一策略。
            # 函数调用的参数结构由 LangChain 单独发送，仍计入预算。
            output_tokens = getattr(self.config, 'agent_context_output_reserve_tokens', 8192)
            chain = self.model().with_structured_output(schema, method='function_calling', include_raw=True)
            retry_prompt = system_prompt
            force_compaction = False
            next_retry_reason = None
            # 模型服务与本地估算对令牌数有分歧时有限重试。
            # 其他 API 错误沿用现有处理流程，避免重复调用工具。
            budget = ensure_external_budget()
            limit = self.config.agent_node_timeout_seconds
            async with asyncio.timeout(limit if budget is None else min(limit, budget)):
                for attempt in range(2):
                    if attempt:
                        ensure_external_budget()
                        retry_started = perf_counter()
                    prepared = prepare_context(context, agent=agent_name, instructions=retry_prompt,
                        schema=schema, config=self.config, output_tokens=output_tokens, force=force_compaction)
                    if attempt:
                        prepared.metrics['provider_request_retry'] = True
                        prepared.metrics['retry_reason'] = next_retry_reason or 'provider_retry'
                    if force_compaction:
                        prepared.metrics['overflow_retry'] = True
                    try:
                        prepared.metrics['provider_request_attempted'] = True
                        response = await chain.ainvoke([
                            SystemMessage(content=prepared.instructions),
                            HumanMessage(content=encode(prepared.payload)),
                        ])
                    except BadRequestError as error:
                        if (attempt or not getattr(self.config, 'agent_context_compaction_enabled', True)
                                or not is_context_overflow(error.body)):
                            raise
                        prepared.metrics['context_overflow_detected'] = True
                        force_compaction = True
                        next_retry_reason = 'context_overflow'
                        continue
                    if isinstance(response, dict) and 'raw' in response and 'parsed' in response:
                        raw = response.get('raw')
                        usage = getattr(raw, 'usage_metadata', None)
                        if usage is None:
                            metadata = getattr(raw, 'response_metadata', None)
                            usage = metadata.get('token_usage') if isinstance(metadata, dict) else None
                        record_provider_usage(prepared.metrics, usage)
                        result = response.get('parsed')
                        if result is None:
                            if attempt:
                                raise ValueError('structured output parsing failed')
                            next_retry_reason = 'structured_output'
                            retry_prompt += '\n上次结构化结果无法解析。请仅依据原始上下文修正字段格式并返回完整对象，不要新增事实。'
                            continue
                    else:
                        result = response
                    try:
                        validated = result if isinstance(result, schema) else schema.model_validate(result)
                    except ValidationError as error:
                        if attempt:
                            raise
                        next_retry_reason = 'structured_output'
                        details = [{'path': list(row['loc']), 'type': row['type'], 'message': row['msg']}
                            for row in error.errors(include_input=False, include_url=False)[:12]]
                        retry_prompt += '\n上次结构化结果校验失败。请仅依据原始上下文修正以下字段错误并返回完整对象；所有缺失事实仍标记为待核实：' + json.dumps(details, ensure_ascii=False)
                        continue
                    break
            logger.info('Agent LLM call completed: agent=%s duration_ms=%d',
                        agent_name, round((perf_counter()-started)*1000))
            return validated
        except (LLMConfigurationError, LLMCallError):
            raise
        except ContextBudgetExceeded as error:
            raise LLMCallError(str(error), code='context_budget_exceeded') from None
        except TimeoutError:
            logger.warning('Agent LLM call timed out: agent=%s', agent_name)
            raise LLMCallError(f'{agent_name}模型调用超时', code='model_timeout') from None
        except APIStatusError as error:
            status = error.status_code
            code = 'model_access_denied' if status in (401, 403) else 'model_rate_limited' if status == 429 else 'model_unavailable' if status >= 500 else 'model_request_invalid'
            raise LLMCallError('规划服务暂未完成本次请求', code=code) from None
        except (APITimeoutError, APIConnectionError):
            raise LLMCallError('模型服务连接超时或网络不可用，请稍后重试', code='model_timeout') from None
        except (ValidationError, ValueError):
            raise LLMCallError('当前步骤的结果尚未通过格式校验', code='model_output_invalid',
                retry_exhausted=True) from None
        except Exception as exc:
            logger.warning('Agent LLM call failed: agent=%s error_type=%s', agent_name, type(exc).__name__)
            raise LLMCallError(f'{agent_name}模型调用失败') from None
        finally:
            if retry_started is not None:
                record_elapsed('retry_ms', retry_started)
