"""按用户隔离并持久化长期出行偏好。"""
from sqlalchemy import select
from app.agents.schemas.memory import LongTermPreferenceProfile
from app.models.agent_memory import AgentPreferenceMemory
from app.models.user import User


def get_profile(db, user_id: int) -> LongTermPreferenceProfile:
    row = db.get(AgentPreferenceMemory, user_id, populate_existing=True)
    return LongTermPreferenceProfile.model_validate(row.profile if row else {})


def save_explicit_preferences(db, user_id: int, preferences: list[str]) -> LongTermPreferenceProfile:
    db.scalar(select(User.id).where(User.id == user_id).with_for_update())
    profile = get_profile(db, user_id).model_dump(mode='json')
    explicit = list(dict.fromkeys([*profile['explicitly_saved'], *[item.strip() for item in preferences if item.strip()]]))[-30:]
    profile['explicitly_saved'] = explicit
    profile['explicit_preferences'] = {f'preference_{index+1}': text
        for index, text in enumerate(explicit)}
    return _persist(db, user_id, profile)


def update_profile(db, user_id: int, update: dict) -> LongTermPreferenceProfile:
    """只更新所有者本次提供且通过类型校验的偏好字段。"""
    db.scalar(select(User.id).where(User.id == user_id).with_for_update())
    profile = get_profile(db, user_id).model_dump(mode='json')
    profile.update({key: value for key, value in update.items()
                    if key not in ('explicitly_saved', 'explicit_preferences')})
    if 'explicitly_saved' in update:
        profile['explicitly_saved'] = list(dict.fromkeys([
            *profile['explicitly_saved'], *[value.strip() for value in update['explicitly_saved'] if value.strip()]]))[-30:]
        profile['explicit_preferences'] = {f'preference_{index+1}': text
            for index, text in enumerate(profile['explicitly_saved'])}
    return _persist(db, user_id, profile)


def _persist(db, user_id: int, profile: dict) -> LongTermPreferenceProfile:
    db.scalar(select(User.id).where(User.id == user_id).with_for_update())
    row = db.get(AgentPreferenceMemory, user_id)
    validated = LongTermPreferenceProfile.model_validate(profile)
    if row:
        row.profile = validated.model_dump(mode='json')
    else:
        row = AgentPreferenceMemory(user_id=user_id, profile=validated.model_dump(mode='json'))
        db.add(row)
    return validated

