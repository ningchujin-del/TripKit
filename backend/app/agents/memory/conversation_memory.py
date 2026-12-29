"""从用户本人已完成的运行中提取有限的会话记忆。"""
from sqlalchemy import select
from app.models.agent_run import AgentRun
from app.agents.memory.preferences import get_profile


def load_memory(db, user_id: int, thread_id: str, destination: str | None = None) -> dict:
    """读取归属于当前用户的会话历史及明确维护的偏好。

    提示词只使用整理后的信息，原始对话和已生成的攻略正文留在原存储中。
    """
    short_query = select(AgentRun).where(
        AgentRun.user_id == user_id,
        AgentRun.status == 'succeeded',
        AgentRun.thread_id == thread_id,
    )
    if destination:
        short_query = short_query.where(AgentRun.region == destination)
    recent = list(db.scalars(short_query.order_by(AgentRun.id.desc()).limit(5)))
    def collect(rows, key):
        values = []
        for row in rows:
            requirements = row.requirements or {}
            value = requirements.get(key)
            if isinstance(value, list):
                values.extend(item for item in value if isinstance(item, str))
            elif isinstance(value, str) and value:
                values.append(value)
        # 优先保留高频偏好，范围限定为用户在出行请求中明确使用过的字段。
        return [value for value, _ in sorted(
            {item: values.count(item) for item in set(values)}.items(),
            key=lambda pair: (-pair[1], pair[0]),
        )[:8]]

    profile = get_profile(db, user_id).model_dump(mode='json')
    recent_context = [{key: (row.requirements or {}).get(key) for key in (
        'destination', 'departure', 'days', 'people', 'budget', 'interests', 'pace')}
        for row in reversed(recent)]
    latest = recent[0] if recent else None
    return {
        'interests': profile['favorite_attraction_categories'],
        'constraints': [profile['travel_pace_preference']] if profile['travel_pace_preference'] else [],
        'recent_destinations': collect(recent, 'destination'),
        'long_term_preferences': profile,
        'recent_requirements': recent_context,
        'latest_guide_document_id': latest.guide_document_id if latest else None,
        'memory_scope': {'owner_user_id': user_id, 'thread_id': thread_id,
                         'destination': destination,
                         'short_term_runs': len(recent)},
    }


_RELEVANT_PROFILE_FIELDS = {
    'travel_master': ('common_travel_types', 'explicitly_saved'),
    'requirement': ('common_travel_types', 'favorite_attraction_categories', 'travel_pace_preference',
                    'dietary_preferences', 'accommodation_preference', 'explicitly_saved'),
    'planner': ('common_travel_types', 'favorite_attraction_categories', 'travel_pace_preference',
                'dietary_preferences', 'accommodation_preference', 'explicitly_saved'),
    'destination': ('favorite_attraction_categories',),
    'itinerary': ('travel_pace_preference', 'favorite_attraction_categories'),
    'food': ('dietary_preferences',),
    'accommodation': ('accommodation_preference',),
    'budget': ('budget_style',),
}

_CURRENT_FIELDS = {
    'common_travel_types': 'travel_type',
    'favorite_attraction_categories': 'interests',
    'travel_pace_preference': 'pace',
    'dietary_preferences': 'food_preference',
    'accommodation_preference': 'accommodation_preference',
    'budget_style': 'budget',
}


def task_memory(state, node):
    memory = state.get('memory_context') or {}
    profile = memory.get('long_term_preferences') or {}
    requirements = state.get('requirements') or {}
    saved = {field: profile[field] for field in _RELEVANT_PROFILE_FIELDS.get(node, ())
             if profile.get(field) and not requirements.get(_CURRENT_FIELDS.get(field))
             and (field != 'dietary_preferences' or not requirements.get('dietary_constraints'))}
    result = {'saved_preferences': saved} if saved else {}
    if node in ('travel_master', 'requirement', 'planner') and memory.get('recent_requirements'):
        result['session_history'] = memory['recent_requirements'][-3:]
    return result
