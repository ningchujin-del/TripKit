"""Only explicit trip adjustments may reuse an owner's short-term conversation."""
from sqlalchemy import select
from fastapi import HTTPException
from app.models.agent_run import AgentRun


def conversation_for_request(db, user_id, requested_id, request_id, destination, *, continuation=False):
    # Request identity also gives concurrent new trips independent threads.
    if not continuation:
        return str(request_id)
    proposed = str(requested_id or request_id)
    previous = db.scalar(select(AgentRun).where(AgentRun.user_id == user_id,
        AgentRun.thread_id == proposed).order_by(AgentRun.id.desc()).limit(1))
    if not requested_id or previous is None:
        raise HTTPException(409, '找不到可继续的旅行会话，请新建旅行')
    if destination and previous.region and previous.region.removesuffix('市') != destination.removesuffix('市'):
        raise HTTPException(422, '更换目的地需要新建旅行会话，不能沿用原旅行的短期记忆')
    return proposed
