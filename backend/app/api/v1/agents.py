import asyncio
import json
from datetime import UTC, datetime
from uuid import UUID
from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request
from fastapi.responses import StreamingResponse
from sqlalchemy import func, select, cast, String, or_, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker
from app.agents.provider import AgentError, ModelProvider
from app.agents.state import GenerateRequest, TravelRequirements
from app.agents.schemas.memory import AdjustmentRequest, PreferenceUpdate
from app.agents.schemas.travel_events import MonitorRequest
from app.agents.schemas.workflow import ContinueRequest
from app.core.config import settings
from app.db.session import get_db
from app.models.access import SystemSetting, GuideDocument
from app.models.agent_run import AgentRun, AgentRunEvent, AgentExecutionLog
from app.models.audit_log import AuditLog
from app.models.user import User, RefreshToken
from app.rbac import require, permissions, current_user, as_utc
from app.core.security import token_hash
from app.services.agent_service import manager, append_event, locked_run, ACTIVE, TERMINAL, WAITING
from app.services.runtime_config import runtime_config
from app.services.geography import domestic_city
from app.services.destination_catalog import require_ready_city, guide_available
from app.agents.memory.preferences import get_profile, update_profile
from app.agents.memory.checkpointer import get_checkpointer, checkpoint_thread_id

router = APIRouter(prefix='/api/agent-runs', tags=['agents'])


def get_provider(db: Session = Depends(get_db)):
    configured, _ = runtime_config(db)
    return ModelProvider(config=configured)


def owned_run(db, run_id, user):
    run = db.get(AgentRun, run_id)
    if not run:
        raise HTTPException(404, '任务不存在')
    if run.user_id != user.id or 'plan.generate' not in permissions(user):
        raise HTTPException(403, '只能访问自己的生成任务')
    if run.guide_document_id:
        doc = db.get(GuideDocument, run.guide_document_id)
        if doc and not guide_available(db, doc):
            raise HTTPException(409, '该任务攻略的目的地或景点尚未开放，需由地区管理员完善系统资料')
    return run


def status_json(db, run):
    doc = db.get(GuideDocument, run.guide_document_id) if run.guide_document_id else None
    if doc and not guide_available(db, doc):
        doc = None
    failure = db.scalar(select(AgentRunEvent).where(AgentRunEvent.run_id == run.id,
        AgentRunEvent.event == 'failure').order_by(AgentRunEvent.id.desc()).limit(1)) if run.status == 'failed' else None
    return {'id': run.id, 'thread_id': run.thread_id, 'region': run.region, 'status': run.status, 'quality': run.outcome, 'document_id': run.guide_document_id, 'guide_document_id': run.guide_document_id,
            'failure_details': failure.payload if failure else None,
            'pending_input': run.pending_input, 'requirements':run.requirements or {}, 'user_input':run.user_input,
            'error': run.error_message, 'plan': doc.payload if doc else None,
            'last_event_id': db.scalar(select(func.max(AgentRunEvent.id)).where(AgentRunEvent.run_id == run.id)) or 0}


def lock_admission(db, user_id):
    if db.get_bind().dialect.name == 'postgresql':
        db.execute(text('SELECT pg_advisory_xact_lock(76328419, 1)'))
    db.scalar(select(User.id).where(User.id == user_id).with_for_update())


def check_capacity(db, user_id, limit, replacing=()):
    active = select(AgentRun.id).where(AgentRun.status.in_(ACTIVE))
    if replacing:
        active = active.where(AgentRun.id.not_in(replacing))
    user_active = active.where(AgentRun.user_id == user_id)
    user_count = db.scalar(select(func.count()).select_from(user_active.subquery()))
    total_count = db.scalar(select(func.count()).select_from(active.subquery()))
    if user_count >= 2 or total_count >= limit:
        raise HTTPException(429, '当前生成任务较多，请等待已有任务完成')


@router.post('', status_code=202)
async def create_run(data: GenerateRequest, user=Depends(require('plan.generate')), db: Session = Depends(get_db), provider=Depends(get_provider)):
    return await _create_run(data, user, db, provider)


async def _create_run(data, user, db, provider, *, continue_existing=False):
    # Serialize conversation validation with history deletion, before reading
    # a parent thread that another request may be removing.
    lock_admission(db, user.id)
    key = str(data.request_id)
    existing = db.scalar(select(AgentRun).where(AgentRun.user_id == user.id, AgentRun.request_key == key))
    requirements = data.requirements.model_dump(mode='json') if data.requirements else {}
    if requirements:
        requirements['destination'] = require_ready_city(db, requirements['destination'])
    for field in ('origin',):
        if requirements.get(field):
            city = domestic_city(requirements[field], db)
            if not city:
                label = '目的地' if field == 'destination' else '出发城市'
                raise HTTPException(422, f'{label}尚未识别，请填写中国城市名称；若名称无误，请联系管理员完善地区目录')
            requirements[field] = city
    if existing:
        # A completed adjustment stores its effective requirements. Retry
        # identity for that command is its immutable instruction + conversation.
        same_adjustment = bool(data.user_change and existing.user_change == data.user_change
                               and existing.thread_id == str(data.conversation_id))
        same_natural_input = bool(data.user_input and existing.user_input == data.user_input)
        if (existing.user_input != data.user_input or
            (existing.workflow_options or {'require_confirmation':False, 'agent_options':{}}) != {'require_confirmation':data.require_confirmation, 'agent_options':data.agent_options} or
            existing.monitor_events != data.monitor_events or (not same_natural_input and not same_adjustment and ({**(existing.requirements or {}), 'origin': (existing.requirements or {}).get('origin', '')} != requirements
                or existing.user_change != data.user_change))):
            raise HTTPException(409, '相同请求编号不能用于不同的旅行需求或调整意见')
        return status_json(db, existing)
    from app.services.travel_sessions import conversation_for_request
    continuing = bool(continue_existing or data.user_change or data.monitor_events)
    thread_id = conversation_for_request(db, user.id, data.conversation_id, data.request_id,
        requirements.get('destination'), continuation=continuing)
    policy = db.get(SystemSetting, 'general')
    if policy and not policy.value.get('generation_enabled', True):
        raise HTTPException(409, '管理员已暂停攻略生成')
    if policy and data.requirements and data.requirements.days > policy.value.get('max_days', 14):
        raise HTTPException(422, '超过系统配置的最大行程天数')
    try:
        provider.ensure_configured()
    except AgentError as error:
        raise HTTPException(503, str(error)) from None
    active_runs = []
    if continuing:
        # A revised request supersedes any active run in this conversation.
        active_runs = list(db.scalars(select(AgentRun).where(
            AgentRun.user_id == user.id, AgentRun.thread_id == thread_id,
            AgentRun.status.in_(ACTIVE),
        ).order_by(AgentRun.id).with_for_update().execution_options(populate_existing=True)))
    replaced_ids = [previous.id for previous in active_runs]
    check_capacity(db, user.id, settings.agent_max_concurrency, replaced_ids)
    if active_runs:
        for previous in active_runs:
            previous.status, previous.outcome = 'cancelled', 'superseded'
            previous.error_message = '用户更新了本次旅行需求，已由新任务替代'
            previous.finished_at = datetime.now(UTC)
            append_event(db, previous.id, 'cancelled', {'run_id': previous.id, 'message': previous.error_message})
    run = AgentRun(user_id=user.id, region=requirements.get('destination'), requirements=requirements,
                   request_key=key, thread_id=thread_id, user_change=data.user_change,
                   monitor_events=data.monitor_events,
                   user_input=data.user_input, workflow_options={'require_confirmation':data.require_confirmation,
                       'agent_options':data.agent_options},
                   started_at=datetime.now(UTC), status='pending')
    db.add(run)
    try:
        db.flush()
        append_event(db, run.id, 'queued', {'run_id': run.id, 'status': 'pending'})
        db.add(AuditLog(operator_id=user.id, action='agent_generate', resource=f'run:{run.id};{run.region}'[:100]))
        db.commit()
    except IntegrityError:
        db.rollback()
        existing = db.scalar(select(AgentRun).where(AgentRun.user_id == user.id, AgentRun.request_key == key))
        if not existing or existing.requirements != requirements:
            raise HTTPException(409, '请求冲突，请重新提交') from None
        return status_json(db, existing)
    response = status_json(db, run)
    factory = sessionmaker(bind=db.get_bind(), expire_on_commit=False)
    # Finish the request's read transaction before background writes begin.
    # This also prevents concurrent transactions on a shared SQLite connection.
    db.rollback()
    for previous_id in replaced_ids:
        manager.cancel(previous_id)
    manager.start(factory, response['id'], model=provider)
    return response


@router.post('/{run_id}/revise', status_code=202)
async def revise_run(run_id: int, data: GenerateRequest, user=Depends(require('plan.generate')),
                     db: Session = Depends(get_db), provider=Depends(get_provider)):
    """Start a replacement run with revised requirements in the same conversation."""
    parent = owned_run(db, run_id, user)
    try:
        conversation_id = UUID(parent.thread_id or str(data.conversation_id or data.request_id))
    except ValueError:
        conversation_id = data.conversation_id or data.request_id
    inherited = parent.workflow_options or {}
    options = {'conversation_id': conversation_id}
    for field in ('require_confirmation', 'agent_options'):
        if field not in data.model_fields_set and field in inherited:
            options[field] = inherited[field]
    revised = data.model_copy(update=options)
    same_city = not revised.requirements or revised.requirements.destination.removesuffix('市') == (parent.region or '').removesuffix('市')
    return await _create_run(revised, user, db, provider, continue_existing=same_city)


@router.post('/{run_id}/adjust', status_code=202)
async def adjust_run(run_id: int, data: AdjustmentRequest, user=Depends(require('plan.generate')),
                     db: Session = Depends(get_db), provider=Depends(get_provider)):
    """Apply a natural-language change using the existing user-owned checkpoint thread."""
    parent = owned_run(db, run_id, user)
    if parent.status != 'succeeded' or not parent.thread_id:
        raise HTTPException(409, '只能调整已完成且有会话记录的攻略')
    existing = db.scalar(select(AgentRun).where(AgentRun.user_id == user.id,
        AgentRun.request_key == str(data.request_id)))
    if existing:
        if existing.thread_id != parent.thread_id or existing.user_change != data.instruction:
            raise HTTPException(409, '相同请求编号不能用于不同的调整意见')
        return status_json(db, existing)
    latest = db.scalar(select(AgentRun.id).where(AgentRun.user_id == user.id,
        AgentRun.thread_id == parent.thread_id, AgentRun.status == 'succeeded')
        .order_by(AgentRun.id.desc()).limit(1))
    if latest != parent.id:
        raise HTTPException(409, '此会话已有更新攻略，请基于最新一轮攻略继续调整')
    try:
        conversation_id = UUID(parent.thread_id)
    except ValueError:
        raise HTTPException(409, '旧会话编号格式不兼容，请重新生成攻略后再调整') from None
    update = GenerateRequest(
        requirements=TravelRequirements.model_validate(parent.requirements),
        request_id=data.request_id, conversation_id=conversation_id,
        user_change=data.instruction,
        **(parent.workflow_options or {}),
    )
    return await _create_run(update, user, db, provider, continue_existing=True)


@router.get('/memory/preferences')
def read_preference_memory(user=Depends(require('plan.generate')), db: Session = Depends(get_db)):
    return get_profile(db, user.id).model_dump(mode='json')


@router.get('/for-guide/{document_id}')
def run_for_guide(document_id: int, user=Depends(require('plan.generate')), db: Session = Depends(get_db)):
    run = db.scalar(select(AgentRun).where(AgentRun.user_id == user.id,
        AgentRun.guide_document_id == document_id, AgentRun.status == 'succeeded').order_by(AgentRun.id.desc()).limit(1))
    if run is None:
        raise HTTPException(404, '该攻略没有可恢复的智能体会话')
    owned_run(db, run.id, user)
    return {'id':run.id, 'thread_id':run.thread_id}


@router.post('/{run_id}/monitor', status_code=202)
async def monitor_run(run_id: int, data: MonitorRequest, user=Depends(require('plan.generate')),
                      db: Session = Depends(get_db), provider=Depends(get_provider)):
    parent = owned_run(db, run_id, user)
    if parent.status != 'succeeded' or not parent.thread_id:
        raise HTTPException(409, '请先完成攻略生成，再检查旅行事件')
    existing = db.scalar(select(AgentRun).where(AgentRun.user_id == user.id,
        AgentRun.request_key == str(data.request_id)))
    if existing:
        if existing.thread_id != parent.thread_id or not existing.monitor_events:
            raise HTTPException(409, '请求编号已用于其他任务')
        return status_json(db, existing)
    latest = db.scalar(select(AgentRun.id).where(AgentRun.user_id == user.id,
        AgentRun.thread_id == parent.thread_id, AgentRun.status == 'succeeded')
        .order_by(AgentRun.id.desc()).limit(1))
    if latest != parent.id:
        raise HTTPException(409, '请基于会话最新攻略检查事件')
    request = GenerateRequest(requirements=TravelRequirements.model_validate(parent.requirements),
        request_id=data.request_id, conversation_id=UUID(parent.thread_id), monitor_events=True,
        require_confirmation=(parent.workflow_options or {}).get('require_confirmation', False),
        agent_options={**(parent.workflow_options or {}).get('agent_options', {}), 'event_monitor': True, 'weather': True})
    return await _create_run(request, user, db, provider, continue_existing=True)


@router.put('/memory/preferences')
def write_preference_memory(data: PreferenceUpdate, user=Depends(require('plan.generate')),
                            db: Session = Depends(get_db)):
    profile = update_profile(db, user.id, data.model_dump(mode='json', exclude_unset=True))
    db.commit()
    return profile.model_dump(mode='json')


@router.get('/memory/threads/{thread_id}')
async def restore_thread(thread_id: UUID, user=Depends(require('plan.generate')), db: Session = Depends(get_db)):
    """Restore the latest owner-authorised turn, including intermediate results."""
    run = db.scalar(select(AgentRun).where(AgentRun.user_id == user.id,
        AgentRun.thread_id == str(thread_id)).order_by(AgentRun.id.desc()).limit(1))
    if run is None:
        raise HTTPException(404, '会话不存在')
    owned_run(db, run.id, user)
    saver = await get_checkpointer(db.get_bind().url.render_as_string(hide_password=False))
    # Saver access returns a checkpoint tuple without creating a model/tool runtime.
    snapshot = await saver.aget_tuple({'configurable': {
        'thread_id': checkpoint_thread_id(user.id, str(thread_id), run.id)}})
    values = snapshot.checkpoint.get('channel_values', {}) if snapshot else {}
    allowed = ('requirements', 'requirement_analysis', 'destination', 'weather', 'transport',
               'accommodation', 'food', 'itinerary', 'transport_plan', 'budget_plan',
               'route_optimization', 'review', 'review_history', 'adjustment_history', 'final_guide',
               'event_monitor', 'event_history', 'weather_analysis')
    return {'thread_id': str(thread_id), 'run_id': run.id, 'status': run.status,
            'state': {key: values[key] for key in allowed if key in values}}


@router.get('/history')
def generation_history(q: str = Query('',max_length=100), before: int | None = Query(None,gt=0),
                       limit: int = Query(30,ge=1,le=50), user=Depends(require('plan.generate')),
                       db: Session = Depends(get_db)):
    # Rank within the authenticated owner's records BEFORE applying pagination.
    # Revisions appear once as a conversation, and cannot leak another account.
    ranked = select(AgentRun.id,func.row_number().over(
        partition_by=func.coalesce(AgentRun.thread_id,cast(AgentRun.id,String)),
        order_by=AgentRun.id.desc()).label('position')).where(AgentRun.user_id==user.id).subquery()
    query = select(AgentRun,GuideDocument.title).join(ranked,ranked.c.id==AgentRun.id).outerjoin(
        GuideDocument,GuideDocument.id==AgentRun.guide_document_id).where(ranked.c.position==1)
    if q.strip():
        term = '%'+q.strip().replace('\\','\\\\').replace('%','\\%').replace('_','\\_')+'%'
        query = query.where(or_(AgentRun.region.ilike(term,escape='\\'),
            AgentRun.user_input.ilike(term,escape='\\'),GuideDocument.title.ilike(term,escape='\\')))
    if before is not None:
        query = query.where(AgentRun.id<before)
    rows = db.execute(query.order_by(AgentRun.id.desc()).limit(limit+1)).all()
    items = []
    for run,title in rows[:limit]:
        req = run.requirements or {}
        name = title or (f"{run.region}{req['days']}日游" if run.region and req.get('days') else run.region or (run.user_input or '旅行规划')[:60])
        items.append(dict(id=run.id,thread_id=run.thread_id,title=name,region=run.region,status=run.status,
            started_at=as_utc(run.started_at).isoformat(),document_id=run.guide_document_id,
            guide_document_id=run.guide_document_id,
            error=(run.error_message or '')[:200]))
    return {'items':items,'next_cursor':items[-1]['id'] if len(rows)>limit else None}


@router.get('/{run_id}')
def run_status(run_id: int, user=Depends(current_user), db: Session = Depends(get_db)):
    return status_json(db, owned_run(db, run_id, user))


@router.delete('/{run_id}/history')
async def delete_generation_history(run_id: int, user=Depends(require('plan.generate')),
                                    db: Session = Depends(get_db)):
    from app.services.planner_history import delete_history
    # Ownership is checked independently of catalog availability: failed or
    # closed-city records must remain deletable by their owner.
    result = await delete_history(db, run_id, user.id, manager.tasks)
    # 保留旧客户端字段，但删除历史不再删除任何攻略。
    return {**result, 'document_ids': []}


@router.post('/{run_id}/continue', status_code=202)
async def continue_run(run_id: int, data: ContinueRequest, user=Depends(require('plan.generate')),
                       db: Session = Depends(get_db), provider=Depends(get_provider)):
    run = owned_run(db, run_id, user)
    if run.status not in WAITING or run.id in manager.tasks:
        raise HTTPException(409, '该任务当前未等待输入或确认')
    newer = db.scalar(select(AgentRun.id).where(AgentRun.user_id == user.id,
        AgentRun.thread_id == run.thread_id, AgentRun.id > run.id,
        AgentRun.status.in_(['pending', 'running', 'succeeded', *WAITING])).limit(1))
    if newer:
        raise HTTPException(409, '会话已存在更新任务，旧方案不能继续确认')
    expected = 'approval' if run.status == 'awaiting_approval' else 'clarification'
    if (expected == 'approval' and data.approve is None) or (expected == 'clarification' and data.answer is None):
        raise HTTPException(422, '补充需求和人工确认不能互相替代')
    configured, policy = runtime_config(db)
    if not policy.generation_enabled:
        raise HTTPException(409, '管理员已暂停攻略生成')
    try:
        provider.ensure_configured()
    except AgentError as error:
        raise HTTPException(503, str(error)) from None
    owner_id = user.id
    checkpoint_id = checkpoint_thread_id(owner_id, run.thread_id or str(run.id), run.id)
    database_url = db.get_bind().url.render_as_string(hide_password=False)
    db.rollback()
    saver = await get_checkpointer(database_url)
    snapshot = await saver.aget_tuple({'configurable': {'thread_id': checkpoint_id}})
    if snapshot is None:
        raise HTTPException(409, '会话检查点不可用，请重新提交旅行需求')
    lock_admission(db, owner_id)
    run = locked_run(db, run_id)
    expected_status = 'awaiting_approval' if expected == 'approval' else 'awaiting_input'
    if run is None or run.user_id != owner_id or run.status != expected_status or run.id in manager.tasks:
        raise HTTPException(409, '任务状态已改变，请刷新后重试')
    newer = db.scalar(select(AgentRun.id).where(AgentRun.user_id == owner_id,
        AgentRun.thread_id == run.thread_id, AgentRun.id > run.id,
        AgentRun.status.in_([*ACTIVE, 'succeeded', *WAITING])).limit(1))
    if newer:
        raise HTTPException(409, '会话已存在更新任务，旧方案不能继续确认')
    check_capacity(db, owner_id, configured.agent_max_concurrency)
    run.status, run.pending_input = 'pending', None
    append_event(db, run.id, 'queued', {'run_id': run.id, 'resume': True, 'decision_kind': expected})
    db.commit()
    response = status_json(db, run)
    factory = sessionmaker(bind=db.get_bind(), expire_on_commit=False)
    db.rollback()
    manager.start(factory, run_id, model=provider, resume=True,
                  resume_value=data.approve if expected == 'approval' else data.answer)
    return response


@router.post('/{run_id}/cancel')
async def cancel_run(run_id: int, user=Depends(current_user), db: Session = Depends(get_db)):
    owned_run(db, run_id, user)
    db.scalar(select(User.id).where(User.id == user.id).with_for_update())
    run = locked_run(db, run_id)
    if run is None:
        raise HTTPException(404, '任务不存在')
    if run.status not in TERMINAL:
        # Persist before responding, including a queued task cancelled before its first step.
        run.status, run.outcome, run.error_message, run.finished_at = 'cancelled', 'cancelled', '用户停止了本次生成', datetime.now(UTC)
        for log in db.scalars(select(AgentExecutionLog).where(AgentExecutionLog.run_id == run.id, AgentExecutionLog.status == 'running')):
            log.status, log.output_summary = 'cancelled', run.error_message
        append_event(db, run.id, 'cancelled', {'run_id': run.id, 'message': run.error_message})
        db.add(AuditLog(operator_id=user.id, action='agent_cancel', resource=f'run:{run.id}'))
        db.commit()
        manager.cancel(run_id)
    return status_json(db, run)


@router.post('/{run_id}/resume', status_code=202)
async def resume_run(run_id: int, user=Depends(require('plan.generate')),
                     db: Session = Depends(get_db), provider=Depends(get_provider)):
    """Explicitly resume pending graph tasks without replaying successful nodes."""
    run = owned_run(db, run_id, user)
    if run.status not in ('failed', 'cancelled') or run.id in manager.tasks:
        raise HTTPException(409, '任务仍在运行或不能恢复，请等待任务停止')
    configured, policy = runtime_config(db)
    if not policy.generation_enabled:
        raise HTTPException(409, '管理员已暂停攻略生成')
    require_ready_city(db, run.region)
    try:
        provider.ensure_configured()
    except AgentError as error:
        raise HTTPException(503, str(error)) from None
    owner_id = user.id
    checkpoint_id = checkpoint_thread_id(owner_id, run.thread_id or str(run.id), run.id)
    database_url = db.get_bind().url.render_as_string(hide_password=False)
    db.rollback()
    saver = await get_checkpointer(database_url)
    snapshot = await saver.aget_tuple({'configurable': {'thread_id': checkpoint_id}})
    if snapshot is None:
        raise HTTPException(409, '没有可恢复的会话检查点，请重新生成')
    lock_admission(db, owner_id)
    # A delete may have committed while the checkpoint was being read.
    run = locked_run(db, run_id)
    if run is None:
        raise HTTPException(404, '任务不存在或已删除')
    if run.status not in ('failed', 'cancelled') or run.id in manager.tasks:
        raise HTTPException(409, '任务状态已改变，请刷新后重试')
    check_capacity(db, owner_id, configured.agent_max_concurrency)
    active_thread = db.scalar(select(AgentRun.id).where(AgentRun.user_id == user.id,
        AgentRun.thread_id == run.thread_id, AgentRun.id != run.id,
        AgentRun.status.in_(['pending', 'running', 'succeeded']), AgentRun.id > run.id).limit(1))
    if active_thread:
        raise HTTPException(409, '此会话已有更新任务，请使用最新一轮结果')
    run.status, run.outcome, run.error_message, run.finished_at = 'pending', None, None, None
    append_event(db, run.id, 'queued', {'run_id': run.id, 'status': 'pending', 'resume': True})
    db.commit()
    response = status_json(db, run)
    factory = sessionmaker(bind=db.get_bind(), expire_on_commit=False)
    db.rollback()
    manager.start(factory, run_id, model=provider, resume=True)
    return response


@router.get('/{run_id}/events')
async def stream_run(run_id: int, request: Request, after: int = Query(default=0, ge=0, le=9223372036854775807), last_event_id: str | None = Header(default=None),
                     user=Depends(current_user), db: Session = Depends(get_db)):
    owned_run(db, run_id, user)
    try:
        last = int(last_event_id or 0)
        if last < 0 or last > 9223372036854775807:
            raise ValueError()
        cursor = max(after, last)
    except ValueError:
        raise HTTPException(422, '无效的事件编号') from None
    factory = sessionmaker(bind=db.get_bind())
    owner_id = user.id
    session_hash = token_hash(request.headers.get('authorization', '').partition(' ')[2])
    db.rollback()

    def poll(cursor):
        with factory() as current:
            account = current.get(User, owner_id)
            session = current.scalar(select(RefreshToken).where(RefreshToken.token_hash == session_hash))
            if not account or account.status != 'active' or 'plan.generate' not in permissions(account) or not session or session.user_id != owner_id or session.revoked_at or as_utc(session.expires_at) <= datetime.now(UTC):
                return [('auth_error', {'message': '账号权限已变更，请重新登录'})], [], True
            # Read status before the page. A concurrent terminal commit can
            # require another poll, but cannot make us miss its final event.
            attempt_start_id = select(func.max(AgentRunEvent.id)).where(
                AgentRunEvent.run_id == run_id, AgentRunEvent.event == 'queued').scalar_subquery()
            row = current.execute(select(AgentRun, attempt_start_id)
                .where(AgentRun.id == run_id, AgentRun.user_id == owner_id)).one_or_none()
            if not row:
                return [('failure', {'message': '运行记录已删除'})], [], True
            run, attempt_start = row
            if run.guide_document_id:
                document = current.get(GuideDocument, run.guide_document_id)
                if document and not guide_available(current, document):
                    return [('failure', {'message': '该攻略的目的地或景点已暂停开放'})], [], True
            rows = current.scalars(select(AgentRunEvent).where(
                AgentRunEvent.run_id == run_id, AgentRunEvent.id > cursor, AgentRunEvent.id >= (attempt_start or 0)
            ).order_by(AgentRunEvent.id).limit(100))
            return [], [(row.id, row.event, row.payload) for row in rows], run.status in TERMINAL | WAITING

    async def events():
        nonlocal cursor
        ticks = 0
        while not await request.is_disconnected():
            # PostgreSQL polling uses a thread-owned, short-lived transaction.
            # Keep SQLite in place for in-memory and single-connection deployments.
            notices, blocks, terminal = (await asyncio.to_thread(poll, cursor)
                if factory.kw['bind'].dialect.name == 'postgresql' else poll(cursor))
            for event, payload in notices:
                yield f'event: {event}\ndata: {json.dumps(payload, ensure_ascii=False)}\n\n'
            for event_id, event, payload in blocks:
                cursor = event_id
                yield f'id: {event_id}\nevent: {event}\ndata: {json.dumps(payload, ensure_ascii=False, allow_nan=False)}\n\n'
            if terminal and len(blocks) < 100:
                return
            if len(blocks) == 100:
                continue
            ticks += 1
            if ticks % 30 == 0:
                yield ': heartbeat\n\n'
            await asyncio.sleep(.5)
    return StreamingResponse(events(), media_type='text/event-stream', headers={'Cache-Control': 'no-cache, no-transform', 'X-Accel-Buffering': 'no'})
