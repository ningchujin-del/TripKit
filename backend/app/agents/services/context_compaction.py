"""编辑本次请求的模型上下文，并提供结构化交接。

只编辑传给模型的 JSON 视图，检查点、引用和工具快照继续作为权威记录。独有事实不得因预算不足被截断。
"""
from contextvars import ContextVar
from copy import deepcopy
from dataclasses import dataclass
import json
import logging
import math
from pathlib import Path
import re

logger = logging.getLogger(__name__)
current_context_metrics = ContextVar('agent_context_metrics', default=None)
COMPACTION_PROMPT = (Path(__file__).resolve().parents[1] / 'prompts' / 'context_compaction.txt').read_text(encoding='utf-8')


class ContextBudgetExceeded(RuntimeError):
    """受保护的输入超出上下文时，请用户缩小任务范围以保全事实。"""


def encode(value):
    return json.dumps(value, ensure_ascii=False, separators=(',', ':'), default=str)


def estimate_tokens(value):
    """为中英文混合文本保守估算令牌数，实际计费以模型服务为准。

    关键调用路径无需下载分词器或访问网络。每个非 ASCII 字符按两个令牌估算，ASCII 字符按三个字符一个令牌估算。
    """
    text = value if isinstance(value, str) else encode(value)
    # 利用底层字符串计数控制并行异步节点的压缩开销。
    ascii_count = len(text.encode('ascii', errors='ignore'))
    return math.ceil(ascii_count/3) + (len(text)-ascii_count)*2 + 16


def is_context_overflow(error):
    """识别模型服务信号，避免保存或记录响应正文。"""
    if isinstance(error, dict):
        error = error.get('error', error)
    text = str(error.get('code', ''))+' '+str(error.get('message', '')) if isinstance(error, dict) else str(error)
    return bool(re.search(r'context_length_exceeded|context_window_exceeded|prompt_too_long|maximum context length|input.{0,20}tokens.{0,20}exceed', text, re.I))


@dataclass(frozen=True)
class PreparedContext:
    payload: dict
    instructions: str
    metrics: dict


_VIEW_ROOTS = {'catalog', 'destination', 'destination_info', 'tourism_knowledge',
               'knowledge', 'current_itinerary', 'itinerary', 'existing_itinerary',
               'route_optimization', 'transport_plan', 'mcp_sources',
               'candidate_attractions', 'scenic_options', 'accommodation_options'}
_DISPLAY_KEYS = {'image_url', 'image_source', 'image_kind', 'imageSource', 'imageKind',
                 'photo', 'map_data', 'mapData', 'paths', 'polyline', 'video_description', 'video_id'}
_HISTORY_KEYS = {'adjustment_history', 'previous_adjustments', 'review_history', 'event_history'}
_INTERN_KEYS = {'description', 'text', 'excerpt', 'facts', 'current_itinerary', 'existing_itinerary'}
_ARCHIVE_MAX_ITEMS = 6
_ARCHIVE_MAX_TOTAL_ITEMS = 12
_ARCHIVE_MAX_TOTAL_CHARS = 8000
_ARCHIVE_MAX_RECORD_CHARS = 1000
_ARCHIVE_MAX_PATHS = 8
_ARCHIVE_FIELDS = {
    'turn', 'requirements_patch', 'replan_days', 'affected_agents', 'issue_codes',
    'outcome', 'resolved', 'remaining', 'revision', 'repair_cycle', 'status',
    'day', 'strategy', 'attempt',
}


def _edit_view(value, *, evidence=False):
    if isinstance(value, list):
        return [_edit_view(row, evidence=evidence) for row in value]
    if not isinstance(value, dict):
        return value
    result = {}
    for key, item in value.items():
        if evidence and key in _DISPLAY_KEYS:
            continue  # 图片和几何数据从状态中读取并渲染。
        if (evidence and key == 'text' and value.get('kind') in ('attraction', 'tool_attraction')
                and isinstance(value.get('facts'), dict) and value['facts'].get('description')):
            continue  # 同一份模型视图仍保留完整事实记录和引用。
        result[key] = _edit_view(item, evidence=evidence or key in _VIEW_ROOTS)
    return result


def _edit_tool_results(payload):
    # JSON 中的几何和图片是展示素材。
    # 车站编号、坐标、票价、时间戳及其他事实字段均保留原值，包括未知值。
    def walk(value):
        if isinstance(value, list):
            return [walk(row) for row in value]
        if not isinstance(value, dict):
            return value
        result = {key: walk(item) for key, item in value.items()}
        if value.get('tool') and isinstance(value.get('text'), str):
            try:
                parsed = json.loads(value['text'])
                if isinstance(parsed, (dict, list)):
                    result['text'] = encode(_edit_view(parsed, evidence=True))
            except (ValueError, TypeError):
                pass  # 截取纯文本证据时须保留原文语义。
        return result
    return walk(payload)


def _archive_histories(payload, keep):
    existing = payload.get('context_archive')
    existing_records = existing.get('records', {}) if isinstance(existing, dict) else {}
    archives = {}

    def archive_record(row):
        if not isinstance(row, dict):
            return None
        compact = {}
        for key, value in row.items():
            if key not in _ARCHIVE_FIELDS:
                continue
            if isinstance(value, str):
                compact[key] = value[:160]
            elif isinstance(value, list):
                compact[key] = [item[:96] if isinstance(item, str) else item
                                for item in value[:16]
                                if item is None or isinstance(item, (str, int, float, bool))]
            elif isinstance(value, dict):
                # 历史补丁仅供参考，只保留体积较小的 JSON 值。
                # 当前需求继续保存在独立字段中。
                if len(encode(value)) <= 320:
                    compact[key] = deepcopy(value)
            elif value is None or isinstance(value, (int, float, bool)):
                compact[key] = value
        if len(encode(compact)) > _ARCHIVE_MAX_RECORD_CHARS:
            compact.pop('requirements_patch', None)
            compact.pop('issue_codes', None)
        return compact if compact and len(encode(compact)) <= _ARCHIVE_MAX_RECORD_CHARS else None

    omitted = {}
    old_omitted = existing.get('omitted_records', {}) if isinstance(existing, dict) else {}
    if isinstance(old_omitted, dict):
        for location, count in list(old_omitted.items())[:_ARCHIVE_MAX_PATHS]:
            if isinstance(location, str) and isinstance(count, int) and count >= 0:
                omitted[location[:160]] = count
    if isinstance(existing_records, dict):
        for location, rows in list(existing_records.items())[-_ARCHIVE_MAX_PATHS:]:
            if not isinstance(rows, list):
                continue
            location = location[:160] if isinstance(location, str) else '/unknown'
            valid_rows = [summary for row in rows if (summary := archive_record(row))]
            dropped = max(0, len(valid_rows)-_ARCHIVE_MAX_ITEMS)
            archives[location] = valid_rows[-_ARCHIVE_MAX_ITEMS:]
            if dropped:
                omitted[location] = omitted.get(location, 0)+dropped

    def walk(value, path=''):
        if isinstance(value, list):
            return [walk(row, f'{path}/{i}') for i, row in enumerate(value)]
        if not isinstance(value, dict):
            return value
        result = {}
        for key, item in value.items():
            location = path+'/'+key
            if key in _HISTORY_KEYS and isinstance(item, list) and len(item) > keep:
                earlier, recent = item[:-keep], item[-keep:]
                summaries = [summary for row in earlier if (summary := archive_record(row))]
                previous = archives.get(location, [])
                combined = [*previous, *summaries]
                dropped = max(0, len(combined)-_ARCHIVE_MAX_ITEMS)
                if dropped:
                    omitted[location] = omitted.get(location, 0)+dropped
                archives[location] = combined[-_ARCHIVE_MAX_ITEMS:]
                result[key] = walk(recent, location)
            else:
                result[key] = walk(item, location)
        return result
    compacted = walk(payload)
    if archives:
        # 旧版检查点中的归档条目可能没有上限，逐条清理后还要应用全局限制。
        while (sum(len(rows) for rows in archives.values()) > _ARCHIVE_MAX_TOTAL_ITEMS
               or len(encode({'records': archives, 'omitted_records': omitted})) > _ARCHIVE_MAX_TOTAL_CHARS):
            first_location = next((location for location, rows in archives.items() if rows), None)
            if first_location is None:
                break
            archives[first_location].pop(0)
            omitted[first_location] = omitted.get(first_location, 0)+1
        compacted['context_archive'] = {'policy': 'bounded_earlier_execution_metadata',
            'records': archives, 'omitted_records': omitted}
    archived_count = sum(len(rows) for rows in archives.values())
    return compacted, archived_count


def record_provider_usage(metrics, usage):
    """附加模型服务报告的用量，响应内容留在原响应中。"""
    if usage is None:
        return False
    if hasattr(usage, 'model_dump'):
        usage = usage.model_dump()
    if not isinstance(usage, dict):
        return False

    def count(*keys):
        for key in keys:
            value = usage.get(key)
            if isinstance(value, int) and not isinstance(value, bool) and value >= 0:
                return value
        return None

    prompt = count('prompt_tokens', 'input_tokens')
    completion = count('completion_tokens', 'output_tokens')
    if prompt is None and completion is None:
        return False
    metrics['provider_prompt_tokens'] = prompt
    metrics['provider_completion_tokens'] = completion
    metrics['provider_usage_source'] = 'provider'
    logger.info('Agent provider usage: agent=%s prompt_tokens=%s completion_tokens=%s',
                metrics.get('agent', 'unknown'), prompt, completion)
    return True


def _intern_repeated(payload):
    """只在同一份待发送数据中使用无损引用，请求之间各自独立。"""
    seen, count = {}, 0
    def walk(value, path='', eligible=False):
        nonlocal count
        if eligible and isinstance(value, (str, dict, list)):
            text = encode(value)
            if len(text) >= 240:
                if text in seen:
                    count += 1
                    return {'$context_ref': seen[text]}
                seen[text] = path
        if isinstance(value, dict):
            return {key: walk(item, path+'/'+key.replace('~', '~0').replace('/', '~1'),
                              key in _INTERN_KEYS or isinstance(item, (dict, list)))
                    for key, item in value.items()}
        if isinstance(value, list):
            return [walk(item, f'{path}/{i}', isinstance(item, (dict, list))) for i, item in enumerate(value)]
        return value
    return walk(payload), count


def _remove_mirrored_observation(payload):
    observation = payload.get('react_observation')
    if not isinstance(observation, dict):
        return payload
    # 用户变更已有权威历史条目，移除会与编辑后当前状态冲突的旧副本。
    mirrors = {'current_requirements': 'requirements', 'current_itinerary': 'itinerary',
               'current_critic_review': 'review', 'previous_adjustments': 'adjustment_history'}
    result = deepcopy(payload)
    for old, current in mirrors.items():
        if current in payload:
            result['react_observation'].pop(old, None)
    return result


def prepare_context(payload, *, agent, instructions, schema, config, output_tokens=0, force=False, extra_tokens=0):
    """计算整个请求的预算，包含指令、结构、输入和预留输出。

    始终可执行快速编辑。达到阈值时先归档旧过程说明，再合并重复证据的引用，直至达到目标。全程保留价格与约束，且无需调用摘要模型或工具。
    """
    original = deepcopy(payload)
    before = estimate_tokens(original)
    enabled = getattr(config, 'agent_context_compaction_enabled', True)
    window = getattr(config, 'agent_context_window_tokens', 65536)
    reserve = max(output_tokens, getattr(config, 'agent_context_output_reserve_tokens', 8192))
    schema_payload = schema.model_json_schema() if hasattr(schema, 'model_json_schema') else schema
    base_static = estimate_tokens(instructions) + estimate_tokens(schema_payload) + 512 + extra_tokens
    static = base_static
    hard = window-reserve-static
    soft = min(hard, int(window*getattr(config, 'agent_context_trigger_ratio', .75))-reserve-static)
    target = min(soft, int(window*getattr(config, 'agent_context_target_ratio', .55))-reserve-static)
    stages, references, archived = [], 0, 0
    result = original
    if enabled:
        edited = _edit_view(result)
        if agent == 'MCPQuery':
            edited = _edit_tool_results(edited)
        if encode(edited) != encode(result):
            result = edited
            stages.append('view_editing')
        if force or estimate_tokens(result) > max(1, soft):
            # 选择目标长度前先为交接指令预留空间。
            # 常规短请求无需附加摘要提示词或调用摘要模型。
            extra = estimate_tokens(COMPACTION_PROMPT)
            soft, target = soft-extra, target-extra
            result = _remove_mirrored_observation(result)
            result, archived = _archive_histories(result, getattr(config, 'agent_context_recent_history', 3))
            stages.append('history_handoff')
            if force or estimate_tokens(result) > max(1, target):
                result, references = _intern_repeated(result)
                if references:
                    stages.append('evidence_references')
        if archived or references:
            static += estimate_tokens(COMPACTION_PROMPT)
            hard = window-reserve-static
        if estimate_tokens(result) > hard:
            raise ContextBudgetExceeded('当前需求与必要证据超过模型上下文容量；请减少本次规划范围，或提高模型上下文窗口配置。未截断景点事实、预算或用户约束。')
    after = estimate_tokens(result)
    metrics = {'agent': agent, 'estimated_input_before': before+base_static,
               'estimated_input_after': after+static, 'estimated_saved_tokens': max(0, before+base_static-after-static),
               'provider_prompt_tokens': None, 'provider_completion_tokens': None,
               'provider_usage_source': 'unavailable',
               'window_tokens': window, 'output_reserve_tokens': reserve, 'stages': stages,
               'reference_count': references, 'archived_histories': archived,
               'target_reached': after <= max(0, target), 'forced': force}
    collector = current_context_metrics.get()
    if collector is not None:
        collector.append(metrics)
    logger.info('Agent context: agent=%s before=%d after=%d stages=%s',
                agent, before+base_static, after+static, ','.join(stages) or 'none')
    return PreparedContext(result, instructions+'\n'+COMPACTION_PROMPT if archived or references else instructions, metrics)


def build_handoff(state):
    """根据状态生成结构化检查点交接信息，事实沿用原始证据。"""
    req = state.get('requirements') or state.get('travel_requirements') or {}
    scope = dict((state.get('memory_context') or {}).get('memory_scope') or {})
    scope['destination'] = req.get('destination')
    recent = state.get('adjustment_history', [])[-3:]
    completed = {row['node'] for row in state.get('node_records', {}).values()
                 if row.get('revision') == state.get('revision', 0)
                 and row.get('status') in ('succeeded', 'skipped', 'cached')}
    pending = [] if state.get('execution_status') == 'completed' else [
        node for node in state.get('repair_nodes', []) if node not in completed]
    return {'version': 1, 'scope': scope, 'requirements': deepcopy(req),
        'revision': state.get('revision', 0), 'decision': state.get('decision', ''),
        'pending_agents': pending, 'completed_agents': sorted(completed),
        'latest_adjustments': [{key: row[key] for key in ('turn', 'instruction', 'requirements_patch', 'replan_days') if key in row}
                               for row in recent],
        'open_issues': deepcopy([row for row in state.get('review', {}).get('issues', []) if row.get('severity') == 'error']),
        'itinerary_days': [{'day': row['day'], 'visits': deepcopy(row.get('visits', []))}
                           for row in state.get('itinerary', {}).get('days', [])],
        'citation_ids': list(dict.fromkeys(row['citation'] for row in state.get('knowledge', {}).get('sources', []) if row.get('citation'))),
        'authority': 'Original state and server evidence remain authoritative; this handoff adds no facts.'}


def handoff_for_prompt(state):
    """仅在当前需求与范围匹配时复用检查点摘要。"""
    saved = state.get('context_handoff') or {}
    req = state.get('requirements') or {}
    scope = (state.get('memory_context') or {}).get('memory_scope') or {}
    if (saved.get('requirements') != req or saved.get('scope', {}).get('destination') != req.get('destination')
            or any(saved.get('scope', {}).get(key) != scope.get(key) for key in ('owner_user_id', 'thread_id'))):
        return {}
    # 需求、行程和引用清单已有独立的权威字段，交接段落无需复制。
    return {key: deepcopy(saved[key]) for key in ('version', 'revision', 'decision', 'pending_agents', 'completed_agents',
                                                  'latest_adjustments', 'open_issues') if key in saved}
