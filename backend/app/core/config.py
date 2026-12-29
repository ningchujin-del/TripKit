from pathlib import Path
from typing import Literal

from pydantic_settings import BaseSettings, SettingsConfigDict
from pydantic import AliasChoices, Field, SecretStr, field_validator, model_validator
from app.core.agent_policy import CollectionPolicy, CostPolicy, ExecutionPolicy, FoodPolicy, RoutePolicy

# .env 固定定位到 backend/ 根目录，不受启动时的工作目录影响
_ENV_FILE = Path(__file__).resolve().parents[2] / ".env"


class Settings(BaseSettings):
    # Exact additional hostnames only; local interface IPs are discovered by the HTTP guard.
    security_allowed_hosts: str = ''
    security_max_body_bytes: int = Field(default=16 * 1024 * 1024, ge=1024, le=32 * 1024 * 1024)
    redis_url: SecretStr = SecretStr('redis://127.0.0.1:6379/0')
    database_url: str = f"sqlite:///{_ENV_FILE.parent / 'tripkit.db'}"

    @model_validator(mode='after')
    def validate_agent_context_budget(self):
        if self.agent_context_output_reserve_tokens >= self.agent_context_window_tokens:
            raise ValueError('agent_context_output_reserve_tokens must be less than agent_context_window_tokens')
        if self.agent_context_target_ratio >= self.agent_context_trigger_ratio:
            raise ValueError('agent_context_target_ratio must be less than agent_context_trigger_ratio')
        if self.agent_context_output_reserve_tokens >= self.agent_context_window_tokens * self.agent_context_target_ratio:
            raise ValueError('agent_context_output_reserve_tokens must leave a positive target input budget')
        return self

    @field_validator('database_url', mode='before')
    @classmethod
    def use_psycopg_driver(cls, value):
        # requirements.txt installs psycopg 3, not the legacy psycopg2 driver.
        if isinstance(value, str):
            for prefix in ('postgresql://', 'postgres://'):
                if value.startswith(prefix):
                    return 'postgresql+psycopg://' + value[len(prefix):]
        return value

    llm_api_key: SecretStr = Field(default=SecretStr(''), validation_alias=AliasChoices('LLM_API_KEY', 'API_KEY', 'DASHSCOPE_API_KEY'))
    llm_base_url: str = Field(default='', validation_alias=AliasChoices('LLM_BASE_URL', 'BASE_URL'))
    llm_model: str = Field(default='', validation_alias=AliasChoices('LLM_MODEL', 'BASE_MODEL'))
    embedding_base_url: str = ''
    embedding_api_key: SecretStr = SecretStr('')
    embedding_model: str = ''
    embedding_dimensions: int = Field(default=0, ge=0, le=16000)
    embedding_send_dimensions: bool = False
    embedding_timeout_seconds: int = Field(default=45, ge=5, le=120)
    vl_embedding_enabled: bool = False
    vl_embedding_url: str = 'https://dashscope.aliyuncs.com/api/v1/services/embeddings/multimodal-embedding/multimodal-embedding'
    vl_embedding_api_key: SecretStr = SecretStr('')
    vl_embedding_model: str = 'qwen3-vl-embedding'
    vl_embedding_dimensions: int = Field(default=1024, ge=1, le=16000)
    vl_embedding_timeout_seconds: int = Field(default=60, ge=5, le=120)
    vl_embedding_min_similarity: float = Field(default=0.15, ge=-1, le=1)
    rag_enabled: bool = True
    rag_top_k: int = Field(default=6, ge=1, le=20)
    rag_min_similarity: float = Field(default=0.25, ge=-1, le=1)
    agent_max_revisions: int = Field(default=2, ge=0, le=12)
    agent_itinerary_max_replans: int = Field(default=2, ge=0, le=10)
    agent_timeout_seconds: int = Field(default=600, ge=30, le=1800)
    agent_node_timeout_seconds: int = Field(default=150, ge=5, le=180)
    agent_node_max_retries: int = Field(default=2, ge=0, le=2)
    agent_max_clarifications: int = Field(default=3, ge=1, le=5)
    agent_max_concurrency: int = Field(default=8, ge=1, le=32)
    agent_food_policy: FoodPolicy = Field(default_factory=FoodPolicy)
    agent_route_policy: RoutePolicy = Field(default_factory=RoutePolicy)
    agent_cost_policy: CostPolicy = Field(default_factory=CostPolicy)
    agent_execution_policy: ExecutionPolicy = Field(default_factory=ExecutionPolicy)
    agent_collection_policy: CollectionPolicy = Field(default_factory=CollectionPolicy)
    # Model-independent client-side context management; match the configured model's window.
    agent_context_compaction_enabled: bool = True
    agent_context_window_tokens: int = Field(default=65536, ge=8192, le=2000000)
    agent_context_output_reserve_tokens: int = Field(default=8192, ge=1024, le=64000)
    agent_context_trigger_ratio: float = Field(default=.75, ge=.3, le=.95)
    agent_context_target_ratio: float = Field(default=.55, ge=.1, le=.9)
    agent_context_recent_history: int = Field(default=3, ge=1, le=10)
    mcp_enabled: bool = True
    amap_maps_api_key: SecretStr = Field(default=SecretStr(''), validation_alias=AliasChoices('AMAP_MAPS_API_KEY', 'AMAP_API_KEY'))
    amap_js_api_key: SecretStr = SecretStr('')
    amap_js_security_code: SecretStr = SecretStr('')
    amap_map_style: str = Field(default='amap://styles/normal', pattern=r'^amap://styles/[A-Za-z0-9_-]{1,64}$')
    bailian_mcp_api_key: SecretStr = SecretStr('')
    amap_metro_mcp_url: SecretStr = SecretStr('')
    amap_metro_mcp_transport: Literal['sse', 'streamable_http'] = 'sse'
    amap_metro_mcp_api_key: SecretStr = SecretStr('')
    amap_metro_mcp_auth: Literal['bearer', 'none'] = 'bearer'
    amap_metro_mcp_tools: str = ''
    admin_amap_mcp_url: SecretStr = SecretStr('')
    modelscope_api_token: SecretStr = SecretStr('')
    rail_12306_mcp_url: SecretStr = SecretStr('')
    rail_12306_mcp_transport: Literal['sse', 'streamable_http'] = 'streamable_http'
    rail_12306_mcp_api_key: SecretStr = SecretStr('')
    rail_12306_mcp_auth: Literal['bearer', 'none'] = 'none'
    rail_12306_mcp_tools: str = ''
    weather_forecast_mcp_url: SecretStr = SecretStr('')
    weather_forecast_mcp_transport: Literal['sse', 'streamable_http'] = 'streamable_http'
    weather_forecast_mcp_api_key: SecretStr = SecretStr('')
    weather_forecast_mcp_auth: Literal['bearer', 'none'] = 'bearer'
    weather_forecast_mcp_tools: str = ''
    dashscope_api_key: SecretStr = SecretStr('')
    # Current conditions are queried separately from dated forecasts.
    # Keep the existing live weather service available under its original env names.
    weather_live_mcp_url: SecretStr = Field(default=SecretStr(''), validation_alias=AliasChoices('WEATHER_LIVE_MCP_URL', 'WEATHER_MCP_URL'))
    weather_live_mcp_transport: Literal['sse', 'streamable_http'] = Field(default='streamable_http', validation_alias=AliasChoices('WEATHER_LIVE_MCP_TRANSPORT', 'WEATHER_MCP_TRANSPORT'))
    weather_live_mcp_api_key: SecretStr = Field(default=SecretStr(''), validation_alias=AliasChoices('WEATHER_LIVE_MCP_API_KEY', 'WEATHER_MCP_API_KEY'))
    weather_live_mcp_auth: Literal['bearer', 'none'] = Field(default='none', validation_alias=AliasChoices('WEATHER_LIVE_MCP_AUTH', 'WEATHER_MCP_AUTH'))
    weather_live_mcp_tools: str = Field(default='', validation_alias=AliasChoices('WEATHER_LIVE_MCP_TOOLS', 'WEATHER_MCP_TOOLS'))
    travel_food_mcp_url: SecretStr = SecretStr('')
    travel_food_mcp_transport: Literal['sse', 'streamable_http'] = 'streamable_http'
    travel_food_mcp_api_key: SecretStr = SecretStr('')
    travel_food_mcp_auth: Literal['bearer', 'none'] = 'none'
    travel_food_mcp_tools: str = 'search_map_poi'
    # Hotel package service. Optional tokens are never borrowed from LLM/Bailian.
    meituan_hotel_mcp_url: SecretStr = SecretStr('')
    meituan_hotel_mcp_transport: Literal['sse', 'streamable_http'] = 'streamable_http'
    meituan_hotel_mcp_api_key: SecretStr = SecretStr('')
    meituan_hotel_mcp_auth: Literal['bearer', 'none'] = 'none'
    meituan_hotel_mcp_tools: str = 'hotel_deals'
    douyin_mcp_url: SecretStr = SecretStr('')
    douyin_mcp_transport: Literal['sse', 'streamable_http'] = 'streamable_http'
    douyin_mcp_api_key: SecretStr = SecretStr('')
    douyin_mcp_auth: Literal['bearer', 'none'] = 'none'
    douyin_mcp_tools: str = ''
    web_search_provider: Literal['public', 'tavily'] = 'public'
    web_search_api_key: SecretStr = SecretStr('')
    mcp_timeout_seconds: int = Field(default=15, ge=2, le=60)
    mcp_total_timeout_seconds: int = Field(default=40, ge=5, le=120)
    mcp_max_tool_calls: int = Field(default=4, ge=1, le=8)
    mcp_max_function_call_rounds: int = Field(default=4, ge=1, le=8)
    # Adapter mode selects by an exposed capability method, never by model name.
    agent_mcp_tool_call_mode: Literal['adapter', 'mcp_decision', 'openai'] = 'adapter'
    mcp_max_result_chars: int = Field(default=18000, ge=1000, le=50000)
    weather_mcp_fallback_enabled: bool = True
    travel_event_feed_urls: str = Field(default='', max_length=16000)
    travel_event_source_hosts: str = Field(default='', max_length=4000)
    travel_event_max_age_hours: int = Field(default=24, ge=1, le=168)

    model_config = SettingsConfigDict(env_file=_ENV_FILE, extra="ignore")


settings = Settings()
