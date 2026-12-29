"""One authorization and execution path for direct and approved deletions."""
from datetime import UTC, datetime
from hashlib import sha256
import json
from fastapi import HTTPException
from sqlalchemy import bindparam, delete, inspect, select, text, update
from sqlalchemy.exc import IntegrityError
from app.models.access import GuideDocument, LocalContent, PersonalData, UserScope
from app.models.agent_run import AgentRun, AgentRunEvent
from app.models.attraction import Attraction
from app.models.community import GuideComment, GuideLike, GuideProfile, GuideView
from app.models.deletion import DeletionRequest
from app.models.destination import Destination
from app.models.role import Role
from app.models.user import RefreshToken, User
from app.rbac import audit, check_region, permissions, region_for, lock_user_administration
from app.agents.memory.checkpointer import checkpoint_thread_id

RESOURCES = {
    'guides': (GuideDocument, 'review.manage', '攻略'),
    'destinations': (Destination, 'destination.manage', '目的地'),
    'attractions': (Attraction, 'attraction.manage', '景点'),
    'local-contents': (LocalContent, 'local_content.manage', '本地内容'),
    'runs': (AgentRun, 'agent.read', '智能体运行记录'),
    'comments': (GuideComment, 'review.manage', '评论'),
    'users': (User, 'user.manage', '用户'),
    'roles': (Role, 'role.manage', '角色'),
}


def is_super(user):
    return any(role.code == 'super_admin' for role in user.roles) and 'deletion.approve' in permissions(user)


def target(db, kind, ident):
    if kind == 'users':
        lock_user_administration(db)
    spec = RESOURCES.get(kind)
    if not spec:
        raise HTTPException(404, '不支持删除此类资源')
    row = db.scalar(select(spec[0]).where(spec[0].id == ident).with_for_update())
    if not row or (kind in ('users', 'comments') and row.status == 'deleted'):
        raise HTTPException(404, '记录不存在或已删除')
    return row


def resource_region(db, kind, row):
    if kind == 'attractions':
        dest = db.get(Destination, row.destination_id)
        return dest.city if dest else ''
    if kind == 'comments':
        doc = db.get(GuideDocument, row.guide_id)
        return doc.region if doc else ''
    if kind == 'destinations':
        return row.city or ''
    if kind == 'users':
        return region_for(db, row) or ''
    return getattr(row, 'region', '') or ''


def authorize(db, user, kind, row, own=False):
    codes = permissions(user)
    if own:
        owner = (kind == 'guides' and row.owner_id == user.id and ('plan.own' in codes or 'community.upload' in codes)) or (kind == 'comments' and row.user_id == user.id and 'community.interact' in codes)
        if not owner:
            raise HTTPException(403, '只能直接删除自己的攻略或评论')
        return
    if RESOURCES[kind][1] not in codes:
        raise HTTPException(403, '没有此资源的管理权限')
    if kind == 'attractions' and not (is_super(user) and 'scope.all' in codes):
        from app.services.destination_catalog import require_regional_operator
        require_regional_operator(db, user, resource_region(db, kind, row))
    check_region(db, user, resource_region(db, kind, row))
    if kind == 'attractions':
        return
    if not is_super(user) and 'deletion.request' not in codes:
        raise HTTPException(403, '没有申请删除资源的权限')


def snapshot(row):
    data = {attr.key: getattr(row, attr.key) for attr in inspect(row).mapper.column_attrs}
    # Passwords and session credentials are never copied into approval records.
    data.pop('password_hash', None)
    if isinstance(row, User):
        data['roles'] = sorted(role.code for role in row.roles)
    if isinstance(row, Role):
        data['permissions'] = sorted(p.code for p in row.permissions)
        data['users'] = sorted(u.id for u in row.users)
    return json.loads(json.dumps(data, sort_keys=True, default=str, ensure_ascii=False))


def fingerprint(data):
    return sha256(json.dumps(data, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def validate_delete(db, user, kind, row):
    if kind == 'runs' and row.status in ('pending', 'running', 'queued', 'cancelling'):
        raise HTTPException(409, '运行中的任务不能删除，请等待任务结束')
    if kind == 'guides' and db.scalar(select(AgentRun.id).where(AgentRun.guide_document_id == row.id, AgentRun.status.in_(['pending', 'running', 'queued', 'cancelling']))):
        raise HTTPException(409, '该攻略仍有关联任务运行，请先停止生成，待任务结束后再删除')
    if kind == 'destinations':
        if db.scalar(select(Attraction.id).where(Attraction.destination_id == row.id)):
            raise HTTPException(409, '目的地下仍有景点或关联行程，请先处理关联数据')
        other_city = db.scalar(select(Destination.id).where(Destination.city == row.city, Destination.id != row.id))
        if not other_city and (db.scalar(select(GuideDocument.id).where(GuideDocument.region == row.city)) or db.scalar(select(UserScope.user_id).where(UserScope.region == row.city)) or db.scalar(select(LocalContent.id).where(LocalContent.region == row.city))):
            raise HTTPException(409, '此城市仍有攻略、地区授权或本地内容，不能删除该城市的最后一个目的地')
    if kind == 'roles':
        if 'scope.all' not in permissions(user):
            raise HTTPException(403, '全局角色配置需要跨地区权限')
        if row.code in ('guest', 'user', 'tourism_admin', 'super_admin') or row.users:
            raise HTTPException(409, '内置角色或已分配用户的角色不能删除')
        if not {p.code for p in row.permissions} <= permissions(user):
            raise HTTPException(403, '不能删除超出自身权限的角色')
    if kind == 'users':
        if db.scalar(select(AgentRun.id).where(AgentRun.user_id == row.id, AgentRun.status.in_(['pending', 'running', 'queued', 'cancelling']))):
            raise HTTPException(409, '此账号仍有运行中的任务，请等待任务结束后删除')
        if row.id == user.id:
            raise HTTPException(409, '不能删除当前登录账号')
        if not permissions(row) <= permissions(user):
            raise HTTPException(403, '不能删除超出自身权限的账号')
        if any(r.code == 'super_admin' for r in row.roles) and row.status == 'active':
            active = db.scalars(select(User).where(User.status == 'active', User.id != row.id))
            if not any(any(r.code == 'super_admin' for r in u.roles) for u in active):
                raise HTTPException(409, '必须保留至少一位启用的系统管理员')


def affected_guide_count(db, attraction_id):
    # JSON 行程按攻略去重统计，不能因同一攻略重复安排景点而重复计数。
    total = 0
    for document in db.scalars(select(GuideDocument)):
        payload = document.payload if isinstance(document.payload, dict) else {}
        days = payload.get('days', [])
        if isinstance(days, list) and any(
                stop.get('attractionId', stop.get('attraction_id')) == attraction_id
                for day in days if isinstance(day, dict)
                for stop in (day.get('stops') if isinstance(day.get('stops'), list) else [])
                if isinstance(stop, dict)):
            total += 1
    return total


def delete_run_checkpoints(db, run):
    if not run.thread_id:
        return
    inspector = inspect(db.connection())
    tables = [table for table in ('checkpoint_writes', 'checkpoint_blobs', 'checkpoints')
              if inspector.has_table(table)]
    if not tables:
        return
    # run.thread_id 是会话 ID；检查点使用带用户及 run 编号的命名空间。
    thread_ids = {checkpoint_thread_id(run.user_id, run.thread_id, run.id)}
    shared_thread = db.scalar(select(AgentRun.id).where(
        AgentRun.id != run.id, AgentRun.user_id == run.user_id, AgentRun.thread_id == run.thread_id).limit(1))
    if not shared_thread:
        thread_ids.add(run.thread_id)
    for table in tables:
        db.execute(text(f'DELETE FROM {table} WHERE thread_id IN :threads').bindparams(
            bindparam('threads', expanding=True)), {'threads': sorted(thread_ids)})


def clean_personal(db, kind, ident):
    key = f'{kind}:{ident}'
    for personal in db.scalars(select(PersonalData)):
        personal.favorites = [v for v in personal.favorites or [] if v != key]
        personal.recent = [v for v in personal.recent or [] if v != key]


def execute_delete(db, kind, row):
    ident = row.id
    if kind == 'guides':
        run_ids = select(AgentRun.id).where(AgentRun.guide_document_id == ident)
        # Completed run progress remains available, but cannot replay a deleted
        # guide from the saved SSE result and restore it into the planner.
        db.execute(delete(AgentRunEvent).where(AgentRunEvent.run_id.in_(run_ids), AgentRunEvent.event == 'result'))
        for model in (GuideComment, GuideLike, GuideProfile, GuideView):
            db.execute(delete(model).where(model.guide_id == ident))
        db.execute(update(AgentRun).where(AgentRun.guide_document_id == ident).values(guide_document_id=None))
        clean_personal(db, 'guide', ident)
    if kind == 'attractions':
        from app.services.knowledge_service import remove_attraction_sources
        remove_attraction_sources(db, [ident])
        clean_personal(db, 'attraction', ident)
    if kind == 'destinations':
        from app.services.knowledge_service import remove_attraction_sources
        remove_attraction_sources(db, list(db.scalars(select(Attraction.id).where(Attraction.destination_id == ident))))
        clean_personal(db, 'destination', ident)
    if kind == 'runs':
        db.execute(delete(AgentRunEvent).where(AgentRunEvent.run_id == ident))
        delete_run_checkpoints(db, row)
    if kind == 'comments':
        db.delete(row)
        return
    if kind == 'users':
        # Retain authorship and audit foreign keys, but remove login/access.
        row.status = 'deleted'
        row.roles = []
        db.execute(update(RefreshToken).where(RefreshToken.user_id == ident).values(revoked_at=datetime.now(UTC)))
        db.execute(delete(UserScope).where(UserScope.user_id == ident))
        return
    db.delete(row)


def request_delete(db, user, kind, ident, reason='', own=False):
    row = target(db, kind, ident)
    authorize(db, user, kind, row, own)
    validate_delete(db, user, kind, row)
    affected_guides = affected_guide_count(db, row.id) if kind == 'attractions' else None
    if own or is_super(user) or kind == 'attractions':
        execute_delete(db, kind, row)
        db.execute(update(DeletionRequest).where(DeletionRequest.pending_key == f'{kind}:{ident}').values(status='invalidated', pending_key=None, review_note='原资源已被直接删除', reviewed_at=datetime.now(UTC)))
        resource = f'{kind}:{ident}'
        if kind == 'attractions':
            resource += f';affected_guides:{affected_guides}'
        audit(db, user, 'resource_delete', resource)
        result = dict(deleted=True, status='deleted', message='已删除，账号删除会保留历史署名和审计记录' if kind == 'users' else '已删除')
        if kind == 'attractions':
            result['affected_guides'] = affected_guides
        return result
    if len(reason.strip()) < 2:
        raise HTTPException(422, '请填写至少两个字的删除原因')
    key = f'{kind}:{ident}'
    previous = db.scalar(select(DeletionRequest).where(DeletionRequest.pending_key == key))
    if previous:
        if previous.requester_id != user.id:
            raise HTTPException(409, '此资源已有待审批的删除申请')
        return dict(deleted=False, status='pending', request_id=previous.id, message='已申请删除，等待系统管理员审批')
    data = snapshot(row)
    request = DeletionRequest(resource_type=kind, resource_id=ident, title=str(getattr(row, 'title', None) or getattr(row, 'name', None) or getattr(row, 'username', None) or f'{RESOURCES[kind][2]} #{ident}')[:200], region=resource_region(db, kind, row), requester_id=user.id, reason=reason.strip(), snapshot=data, fingerprint=fingerprint(data), pending_key=key)
    try:
        with db.begin_nested():
            db.add(request)
            db.flush()
    except IntegrityError:
        raise HTTPException(409, '此资源已有待审批的删除申请，请刷新列表') from None
    audit(db, user, 'deletion_request', f'{key};request:{request.id}')
    return dict(deleted=False, status='pending', request_id=request.id, message='删除申请已提交；审批通过后才会删除')
