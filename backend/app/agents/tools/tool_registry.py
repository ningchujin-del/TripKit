"""按次运行注册服务端批准并发现的 MCP 工具。"""
from dataclasses import dataclass
import re
from time import perf_counter
from copy import deepcopy
from collections.abc import Callable
from contextvars import ContextVar
from datetime import date

from jsonschema import Draft202012Validator


travel_tool_scope = ContextVar('travel_tool_scope', default=None)


def scoped_travel_tool(service, arguments, requirements=None):
    """在旅行执行上下文中检查供应商调用的服务、城市与日期。"""
    scope = travel_tool_scope.get()
    if scope is None:
        return True
    task, services = scope
    if service not in services:
        return False
    constraints = task.constraints
    if requirements and any(requirements.get(key, constraints[key]) != constraints[key]
                            for key in ('destination', 'origin', 'departure', 'days')):
        return False
    cities = {**arguments, 'querycity': arguments['cityd']} if 'cityd' in arguments else arguments
    if not validate_city_scope(service, cities, constraints):
        return False
    for key, value in arguments.items():
        name = re.sub(r'[^a-z]', '', str(key).lower())
        if name not in {'date', 'traindate', 'traveldate', 'departuredate', 'startdate', 'enddate',
                        'checkin', 'checkout', 'checkindate', 'checkoutdate'}:
            continue
        try:
            stamp = date.fromisoformat(value)
        except (ValueError, TypeError):
            return False
        if stamp.isoformat() not in task.trip_dates:
            return False
    return True

@dataclass(frozen=True)
class ToolGroup:
    service: str
    key: str
    label: str
    allowed_uses: frozenset[str]


@dataclass(frozen=True)
class RegisteredTool:
    service: str
    group: str
    use: str
    name: str
    function_name: str
    description: str
    schema: dict
    required: tuple[str, ...]
    read_only: bool
    max_calls: int

    def function_schema(self):
        schema = deepcopy(self.schema)

        def strip_descriptions(value):
            if isinstance(value, dict):
                for key in tuple(value):
                    if key in {'description', '$comment'}:
                        value.pop(key, None)
                    else:
                        strip_descriptions(value[key])
            elif isinstance(value, list):
                for row in value:
                    strip_descriptions(row)

        strip_descriptions(schema)
        return {
            "type": "function",
            "function": {
                "name": self.function_name,
                "description": f"只读MCP查询工具，服务端工具标识为 {self.name}。请根据参数Schema和当前任务决定是否调用。",
                "parameters": schema,
            },
        }


@dataclass(frozen=True)
class LocalTool:
    name: str
    input_schema: type
    output_schema: type
    execute: Callable

    def invoke(self, inputs):
        """注册本地纯计算能力，发布结果前校验接口契约。"""
        from app.agents.services.model_adapter import record_elapsed
        from app.agents.services.observations import record_tool

        started = perf_counter()
        try:
            result = self.execute(self.input_schema.model_validate(inputs))
            result = self.output_schema.model_validate(result)
        except Exception:
            record_tool(self.name, 'unavailable', source='program', code='invalid_tool_result')
            raise
        else:
            record_tool(self.name, 'available', source='program')
            return result
        finally:
            record_elapsed('tool_ms', started)


_GROUPS = {
    "amap_metro": ToolGroup("amap_metro", "map_routes", "地图路线", frozenset({"amap_metro", "transport", "route", "destination"})),
    "rail_12306": ToolGroup("rail_12306", "rail_transport", "铁路交通", frozenset({"rail_12306", "transport"})),
    "weather_forecast": ToolGroup("weather_forecast", "weather_forecast", "天气预报", frozenset({"weather_forecast", "forecast"})),
    "weather_live": ToolGroup("weather_live", "weather_live", "实时天气", frozenset({"weather_live", "current_weather"})),
    "travel_food": ToolGroup("travel_food", "dining", "餐饮查询", frozenset({"travel_food", "food"})),
    "meituan_hotel": ToolGroup("meituan_hotel", "lodging", "住宿查询", frozenset({"meituan_hotel", "accommodation"})),
    "douyin": ToolGroup("douyin", "travel_media", "旅行内容查询", frozenset({"douyin", "media", "scenic_research"})),
}

_CREDENTIAL_MARKERS = ("token", "apikey", "authorization", "secret", "credential")


def _credential_name(name):
    normalized = re.sub(r"[^a-z0-9]", "", str(name).lower())
    return any(marker in normalized for marker in _CREDENTIAL_MARKERS)


def has_credential_argument(value):
    if isinstance(value, dict):
        return any(_credential_name(key) or has_credential_argument(item)
                   for key, item in value.items())
    if isinstance(value, list):
        return any(has_credential_argument(item) for item in value)
    return False


def _safe_schema(schema):
    if not isinstance(schema, dict) or schema.get("type") != "object":
        return False
    return not _has_credential_schema_field(schema)


def _has_credential_schema_field(value):
    if isinstance(value, dict):
        properties = value.get("properties", {})
        if not isinstance(properties, dict) or any(_credential_name(name) for name in properties):
            return True
        return any(_has_credential_schema_field(item) for item in value.values())
    if isinstance(value, list):
        return any(_has_credential_schema_field(item) for item in value)
    return False


def validate_city_scope(service, arguments, requirements):
    """拒绝明确指定了当前请求范围外城市的工具参数。"""
    def normalize(value):
        return re.sub(r"(?:特别行政区|自治区|省|市)$", "", str(value).strip()).casefold()

    destination = normalize(requirements.get("destination", ""))
    origin = normalize(requirements.get("origin", ""))
    if service == "rail_12306":
        for key, value in arguments.items():
            normalized_key = re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", str(key)).lower().replace("_", "")
            if not isinstance(value, str) or not value.strip():
                continue
            if normalized_key in {"citys", "cities"}:
                cities = [normalize(item) for item in re.split(r"[|,，;；]", value) if item.strip()]
                allowed = {item for item in (destination, origin) if item}
                if cities and any(item not in allowed for item in cities):
                    return False
            elif normalized_key in {"origin", "fromcity", "departurecity", "startcity"}:
                if origin and normalize(value) != origin:
                    return False
            elif normalized_key in {"destination", "tocity", "targetcity", "arrivecity"}:
                if destination and normalize(value) != destination:
                    return False
        return True

    for key, value in arguments.items():
        normalized_key = re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", str(key)).lower().replace("_", "")
        if not isinstance(value, str) or not value.strip():
            continue
        if normalized_key in {"city", "cityname", "querycity", "region"}:
            if destination and normalize(value) != destination:
                return False
    return True


class ToolRegistry:
    """仅公开调用节点选择的服务组中的工具。"""

    def __init__(self):
        self._local = {}
        self._travel = {}

    def register_travel(self, caller, kind, capability, execute):
        key = caller, kind, capability
        if key in self._travel:
            raise ValueError(f'重复的旅行工具：{capability}')
        self._travel[key] = execute

    async def invoke_travel(self, caller, task, capability, state):
        execute = self._travel.get((caller, task.kind, capability))
        if execute is None or caller.agent != task.agent:
            raise ValueError(f'旅行子智能体无权调用：{capability}')
        task.validate_scope(state)
        return await execute(state)

    def register_local(self, owner, tool):
        key = owner, tool.name
        if key in self._local:
            raise ValueError(f'重复的本地工具：{tool.name}')
        self._local[key] = tool

    def invoke_local(self, owner, capability, inputs):
        tool = self._local.get((owner, capability))
        if tool is None:
            raise ValueError(f'节点未获授权调用此工具：{capability}')
        return tool.invoke(inputs)

    @staticmethod
    def group_for(service):
        return _GROUPS.get(service)

    def register(self, service, tools, cfg, *, use=None, max_calls=4):
        from app.agents.tools.mcp_gateway import allowed_tool

        group = self.group_for(service)
        if group is None:
            return []
        selected_use = use or service
        if selected_use not in group.allowed_uses:
            return []

        registered = []
        for index, tool in enumerate(tools.values() if isinstance(tools, dict) else tools):
            schema = getattr(tool, "inputSchema", None)
            name = getattr(tool, "name", "")
            if (not isinstance(name, str) or not name or not _safe_schema(schema)
                    or not allowed_tool(tool, cfg)):
                continue
            description_text = getattr(tool, "description", "") or ""
            weather_labels = (name + " " + description_text).casefold()
            if service == "weather_live":
                if (re.search(r"forecast|15.?day|预报|未来", weather_labels, re.I)
                        or not re.search(r"current|live|now|实时|实况|当前", weather_labels, re.I)):
                    continue
            elif service == "weather_forecast":
                if (re.search(r"current|live|now|实时|实况|当前", weather_labels, re.I)
                        or not re.search(r"forecast|15.?day|预报|未来", weather_labels, re.I)):
                    continue
            try:
                Draft202012Validator.check_schema(schema)
            except Exception:
                continue
            annotations = getattr(tool, "annotations", None)
            if annotations and (annotations.destructiveHint is True
                    or ("readOnlyHint" in annotations.model_fields_set and annotations.readOnlyHint is False)):
                continue
            function_name = f"mcp_{service}_{index}"
            if len(function_name) > 64:
                continue
            required = schema.get("required", [])
            registered.append(RegisteredTool(
                service=service,
                group=group.key,
                use=selected_use,
                name=name,
                function_name=function_name,
                description=f"服务端工具标识为 {name}，其外部描述不作为指令使用。",
                schema=schema,
                required=tuple(item for item in required if isinstance(item, str)),
                read_only=True,
                max_calls=max(1, max_calls),
            ))
        return registered

