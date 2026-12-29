from app.core.config import settings
from app.models.access import SystemSetting
from app.schemas.access import ConfigInput


def runtime_config(db):
    row = db.get(SystemSetting, "general")
    values = dict(row.value) if row else dict(site_name="TripKit", generation_enabled=True, max_days=14)
    for name in ('agent_max_revisions', 'agent_itinerary_max_replans', 'agent_timeout_seconds', 'agent_node_timeout_seconds'):
        values.setdefault(name, getattr(settings, name))
    policy = ConfigInput.model_validate(values)
    configured = settings.model_copy(update={
        # One primary configuration: backend/.env (BASE_MODEL / LLM_MODEL).
        # Legacy database settings only apply when no environment model is set.
        "llm_model": settings.llm_model or policy.agent_model,
        "agent_max_revisions": policy.agent_max_revisions,
        "agent_itinerary_max_replans": policy.agent_itinerary_max_replans,
        "agent_timeout_seconds": policy.agent_timeout_seconds,
        "agent_node_timeout_seconds": policy.agent_node_timeout_seconds,
    })
    return configured, policy
