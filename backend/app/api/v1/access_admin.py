from datetime import UTC, datetime
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select, func
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from app.db.session import get_db
from app.models.user import User, RefreshToken
from app.models.role import Role
from app.models.permission import Permission
from app.models.audit_log import AuditLog
from app.models.destination import Destination
from app.models.agent_run import AgentRun, AgentExecutionLog
from app.models.access import GuideDocument, SystemSetting, UserScope
from app.core.security import hash_password
from app.rbac import require, permissions, user_json, region_for, check_region, audit, as_utc, ROLE_KEYS
from app.rbac import check_account_scope, lock_user_administration
from app.schemas.access import UserCreate, UserEdit, RoleInput, ConfigInput, ReviewInput, DestinationInput, AdminAccountInput
from app.services.regions import get_city, generate_public_id

router = APIRouter(prefix="/api/admin", tags=["administration"])


def commit(db):
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "名称、编号或邮箱已存在，请检查后重试")


def get_or_404(db, model, key):
    item = db.get(model, key)
    if not item:
        raise HTTPException(404, "记录不存在")
    return item


def role_json(role):
    return {"id": role.id, "name": role.name, "code": role.code, "key": ROLE_KEYS.get(role.code, role.code.upper()), "description": role.description,
            "permissions": sorted(p.code for p in role.permissions), "users": [{"id": u.id, "username": u.username} for u in role.users],
            "protected": role.code in ("guest", "super_admin")}


def roles_for(db, ids):
    roles = list(db.scalars(select(Role).where(Role.id.in_(ids))))
    if len(roles) != len(set(ids)):
        raise HTTPException(422, "包含不存在的角色")
    if any(role.code == 'guest' for role in roles):
        raise HTTPException(422, '游客无需创建账号，请选择普通用户或管理员角色')
    return roles


def set_scope(db, target, region):
    scope = db.get(UserScope, target.id)
    if not scope:
        db.add(UserScope(user_id=target.id, region=region))
    else:
        scope.region = region


@router.get("/roles")
def roles(user=Depends(require("role.manage")), db: Session = Depends(get_db)):
    if 'scope.all' not in permissions(user):
        raise HTTPException(403, '全局角色配置需要跨地区权限')
    return [role_json(r) for r in db.scalars(select(Role).order_by(Role.id))]


@router.get("/permissions")
def permission_list(user=Depends(require("role.manage")), db: Session = Depends(get_db)):
    return [{"code": p.code, "name": p.name, "resource": p.resource} for p in db.scalars(select(Permission).order_by(Permission.id))]


def apply_role(db, role, data):
    found = list(db.scalars(select(Permission).where(Permission.code.in_(data.permissions))))
    if len(found) != len(set(data.permissions)):
        raise HTTPException(422, "包含未注册的权限")
    role.name, role.code, role.description, role.permissions = data.name, data.code, data.description, found


@router.post("/roles", status_code=201)
def create_role(data: RoleInput, user=Depends(require("role.manage")), db: Session = Depends(get_db)):
    if 'scope.all' not in permissions(user):
        raise HTTPException(403, '全局角色配置需要跨地区权限')
    if not set(data.permissions) <= permissions(user):
        raise HTTPException(403, "不能授予自己未拥有的权限")
    role = Role()
    apply_role(db, role, data)
    db.add(role)
    audit(db, user, "role_create", data.code)
    commit(db)
    return role_json(role)


@router.put("/roles/{role_id}")
def update_role(role_id: int, data: RoleInput, user=Depends(require("role.manage")), db: Session = Depends(get_db)):
    if 'scope.all' not in permissions(user):
        raise HTTPException(403, '全局角色配置需要跨地区权限')
    role = get_or_404(db, Role, role_id)
    if role.code in ("guest", "super_admin"):
        raise HTTPException(409, "游客与系统管理员为受保护的基础角色")
    if not (set(data.permissions) | {p.code for p in role.permissions}) <= permissions(user):
        raise HTTPException(403, "不能修改或授予自己未拥有的权限")
    if role.code in ("user", "tourism_admin") and data.code != role.code:
        raise HTTPException(409, "内置角色编号不可变更")
    apply_role(db, role, data)
    audit(db, user, "role_update", f"role:{role_id}")
    commit(db)
    return role_json(role)


@router.delete("/roles/{role_id}")
def delete_role(role_id: int, user=Depends(require("role.manage")), db: Session = Depends(get_db)):
    from app.services.deletion_service import request_delete
    result = request_delete(db, user, 'roles', role_id)
    commit(db)
    return result



@router.get("/users")
def users(role: str = '', permission: str = '', province: str = '', city: str = '',
          user=Depends(require("user.manage")), db: Session = Depends(get_db)):
    query = select(User).where(User.status != 'deleted').order_by(User.id)
    if 'scope.all' not in permissions(user):
        # Match the same scope semantics as mutations; a role permission alone is not global access.
        query = query.outerjoin(UserScope, UserScope.user_id == User.id).where(
            func.coalesce(func.nullif(UserScope.region, ''), User.home_city) == (region_for(db, user) or '__none__'))
    if role:
        query = query.where(User.roles.any(Role.code == role))
    if permission:
        query = query.where(User.roles.any(Role.permissions.any(Permission.code == permission)))
    if province:
        query = query.where(User.home_province == province)
    if city:
        query = query.where(User.home_city == city)
    return [user_json(db, u) for u in db.scalars(query)]


@router.get("/role-options")
def role_options(user=Depends(require("user.manage")), db: Session = Depends(get_db)):
    return [{"id": r.id, "name": r.name, "code": r.code, "permissions": sorted(p.code for p in r.permissions)} for r in db.scalars(select(Role).where(Role.code != 'guest'))]


@router.post("/users", status_code=201)
def create_user(data: UserCreate, user=Depends(require("user.manage")), db: Session = Depends(get_db)):
    roles = roles_for(db, data.role_ids)
    city = get_city(db, data.city, data.province, require_plate=True)
    check_region(db, user, data.region or city.city)
    # A new regional account uses its selected city by default; explicit scopes
    # remain supported for existing API clients with distinct home locations.
    if any(r.code == 'tourism_admin' for r in roles) and not data.region:
        data.region = city.city
    if all(r.code == 'user' for r in roles):
        data.region = ''
    if not {p.code for r in roles for p in r.permissions} <= permissions(user):
        raise HTTPException(403, "不能分配超出自身权限的角色")
    if any(r.code == "tourism_admin" for r in roles) and not data.region:
        raise HTTPException(422, "地方管理员必须分配地区")
    if any(r.code == "tourism_admin" for r in roles) and "region.manage" not in permissions(user):
        raise HTTPException(403, "没有分配地区管理员的权限")
    if data.region:
        get_city(db, data.region)
    target = User(username=data.username, email=data.email, password_hash=hash_password(data.password), roles=roles,
                  home_city=city.city, home_province=city.province, public_id=generate_public_id(db, city.city))
    db.add(target)
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "用户名或邮箱已存在")
    set_scope(db, target, data.region)
    audit(db, user, "user_create", f"user:{target.id}")
    commit(db)
    return user_json(db, target)


@router.put('/users/{user_id}/profile')
def edit_user_profile(user_id: int, data: AdminAccountInput, user=Depends(require('user.manage')), db: Session = Depends(get_db)):
    from app.api.v1.access_auth import apply_account
    target = db.scalar(select(User).where(User.id == user_id).with_for_update())
    if not target or target.status == 'deleted':
        raise HTTPException(404, '账号不存在')
    if not permissions(target) <= permissions(user):
        raise HTTPException(403, '不能修改超出自身权限的账号')
    check_region(db, user, region_for(db, target) or target.home_city or '')
    apply_account(db, target, data)
    if data.password:
        target.password_hash = hash_password(data.password)
        with db.no_autoflush:
            for session in db.scalars(select(RefreshToken).where(RefreshToken.user_id == target.id, RefreshToken.revoked_at.is_(None))):
                session.revoked_at = datetime.now(UTC)
    audit(db, user, 'user_profile_update', f'user:{target.id}')
    commit(db)
    return user_json(db, target)


@router.put("/users/{user_id}")
def update_user(user_id: int, data: UserEdit, user=Depends(require("user.manage")), db: Session = Depends(get_db)):
    # Lock administrator rows before changes to serialize last-admin checks on PostgreSQL.
    lock_user_administration(db)
    list(db.scalars(select(User).order_by(User.id).with_for_update()))
    target = get_or_404(db, User, user_id)
    check_account_scope(db, user, target)
    if target.status == "deleted":
        raise HTTPException(404, "账号已删除")
    roles = roles_for(db, data.role_ids)
    if all(r.code == 'user' for r in roles):
        data.region = ''
    check_region(db, user, data.region or target.home_city or '')
    if not {p.code for r in [*roles, *target.roles] for p in r.permissions} <= permissions(user):
        raise HTTPException(403, "不能修改或分配超出自身权限的账号")
    if any(r.code == "tourism_admin" for r in roles) and not data.region:
        raise HTTPException(422, "地方管理员必须分配地区")
    is_admin = lambda u: u.status == "active" and any(r.code == "super_admin" for r in u.roles)
    if (any(r.code == "tourism_admin" for r in [*target.roles, *roles]) and
            (data.region != region_for(db, target) or {r.id for r in roles} != {r.id for r in target.roles}) and
            "region.manage" not in permissions(user)):
        raise HTTPException(403, "没有变更地区管理员管辖城市或角色的权限")
    removing = data.status != "active" or not any(r.code == "super_admin" for r in roles)
    if data.region and data.region != region_for(db, target):
        get_city(db, data.region)
    if is_admin(target) and removing and not any(is_admin(u) for u in db.scalars(select(User).where(User.id != user_id))):
        raise HTTPException(409, "必须保留至少一位启用的系统管理员")
    target.status, target.roles = data.status, roles
    set_scope(db, target, data.region)
    for session in db.scalars(select(RefreshToken).where(RefreshToken.user_id == user_id, RefreshToken.revoked_at.is_(None))):
        session.revoked_at = datetime.now(UTC)
    audit(db, user, "user_access_update", f"user:{user_id}")
    commit(db)
    return user_json(db, target)


@router.get("/overview")
def overview(user=Depends(require("stats.read")), db: Session = Depends(get_db)):
    query = select(GuideDocument)
    if "scope.all" not in permissions(user):
        query = query.where(GuideDocument.region == (region_for(db, user) or "__none__"))
    docs = list(db.scalars(query))
    return {"guides": len(docs), "pending": sum(d.status == "pending" for d in docs), "published": sum(d.status == "published" for d in docs), "region": region_for(db, user), "all_regions": "scope.all" in permissions(user)}


def document_json(db, doc):
    from app.services.guide_covers import guide_cover
    return {"id": doc.id, "title": doc.title, "region": doc.region, "status": doc.status, "owner": get_or_404(db, User, doc.owner_id).username,
            "owner_id": doc.owner_id, "review_note": doc.review_note, "updated_at": as_utc(doc.updated_at), "payload": doc.payload,"cover":guide_cover(db,doc)}


@router.get("/reviews")
def reviews(user=Depends(require("review.manage")), db: Session = Depends(get_db)):
    query = select(GuideDocument).where(GuideDocument.status.in_(["pending", "published", "rejected"]))
    if "scope.all" not in permissions(user):
        query = query.where(GuideDocument.region == (region_for(db, user) or "__none__"))
    from app.services.guide_refresh import guide_available_after_refresh
    result = []
    for document in db.scalars(query.order_by(GuideDocument.updated_at.desc())):
        available, refreshed = guide_available_after_refresh(db, document, document.payload)
        stale_stops = any(stop.get('stale') is True
                          for day in refreshed.get('days', []) if isinstance(day, dict)
                          for stop in day.get('stops', []) if isinstance(stop, dict))
        result.append({**document_json(db, document), 'stale': not available or stale_stops})
    return result


@router.post("/reviews/{document_id}")
def review(document_id: int, data: ReviewInput, user=Depends(require("review.manage")), db: Session = Depends(get_db)):
    doc = db.scalar(select(GuideDocument).where(GuideDocument.id == document_id).with_for_update())
    if not doc:
        raise HTTPException(404, "攻略不存在")
    check_region(db, user, doc.region)
    if doc.owner_id == user.id:
        raise HTTPException(403, "不能审核自己的攻略")
    if doc.status != "pending":
        raise HTTPException(409, "此攻略当前不在待审核状态")
    if data.decision == 'published':
        from app.services.destination_catalog import validate_guide_catalog
        doc.payload = validate_guide_catalog(db, doc.payload)
        from app.services.guide_covers import validate_cover_selection
        validate_cover_selection(db,doc.payload)
    doc.status, doc.review_note, doc.updated_at = data.decision, data.note, datetime.now(UTC)
    audit(db, user, "review_" + data.decision, f"guide:{doc.id}")
    commit(db)
    return document_json(db, doc)


@router.get("/destinations")
def destinations(user=Depends(require("destination.manage")), db: Session = Depends(get_db)):
    from app.services.destination_catalog import regional_operators, ready_destination_ids, destination_status
    query = select(Destination)
    if "scope.all" not in permissions(user):
        query = query.where(Destination.city == (region_for(db, user) or "__none__"))
    operators, ready = regional_operators(db), ready_destination_ids(db)
    return [{"id": d.id, "name": d.name, "country": d.country, "province": d.province or "", "city": d.city, "description": d.description,
             "created_by_id": d.created_by_id, "planning_ready": d.id in ready,
             "planning_status": destination_status(db, d, operators, ready)} for d in db.scalars(query)]


@router.post("/destinations", status_code=201)
def create_destination(data: DestinationInput, user=Depends(require("destination.manage")), db: Session = Depends(get_db)):
    from app.services.destination_catalog import require_regional_operator
    require_regional_operator(db, user, data.city)
    if data.country != '中国':
        raise HTTPException(422, '仅能创建中国境内目的地')
    get_city(db, data.city, data.province)
    check_region(db, user, data.city)
    dest = Destination(**data.model_dump(), created_by_id=user.id)
    db.add(dest)
    audit(db, user, "destination_create", data.name)
    commit(db)
    return {"id": dest.id}


@router.put("/destinations/{destination_id}")
def update_destination(destination_id: int, data: DestinationInput, user=Depends(require("destination.manage")), db: Session = Depends(get_db)):
    get_city(db, data.city, data.province)
    dest = get_or_404(db, Destination, destination_id)
    from app.services.destination_catalog import require_regional_operator
    require_regional_operator(db, user, dest.city)
    check_region(db, user, dest.city)
    check_region(db, user, data.city)
    if dest.city != data.city or data.country != '中国':
        raise HTTPException(422, '目的地不能跨城市迁移或更改国家，请由目标城市地区管理员重新创建')
    for key, value in data.model_dump().items():
        setattr(dest, key, value)
    audit(db, user, "destination_update", f"destination:{dest.id}")
    commit(db)
    return {"ok": True}


@router.get("/runs")
def runs(user=Depends(require("agent.read")), db: Session = Depends(get_db)):
    result = []
    real = select(AgentRun).where(AgentRun.request_key.is_not(None))
    if 'scope.all' not in permissions(user):
        real = real.where(AgentRun.region == (region_for(db, user) or '__none__'))
    records = list(db.scalars(real.order_by(AgentRun.id.desc()).limit(200)))
    # Fetch all node rows once, rather than one query for every run in the list.
    from collections import defaultdict
    by_run = defaultdict(list)
    for log in db.scalars(select(AgentExecutionLog).where(
            AgentExecutionLog.run_id.in_([run.id for run in records])).order_by(AgentExecutionLog.id)):
        by_run[log.run_id].append(log)
    for run in records:
        nodes = [{'name': log.node_name, 'status': log.status, 'duration_ms': log.duration_ms,
                  'detail': log.output_summary or '', 'attempt': log.input_summary}
                 for log in by_run[run.id]]
        result.append({'id': 'real-'+str(run.id), 'run_id': run.id, 'mode': 'agents', 'user_id': run.user_id,
                       'region': run.region, 'status': run.status, 'quality': run.outcome, 'nodes': nodes,
                       'error': run.error_message, 'created_at': as_utc(run.started_at)})
    return sorted(result, key=lambda row: row['created_at'], reverse=True)[:200]


@router.get("/config")
def config(user=Depends(require("config.manage")), db: Session = Depends(get_db)):
    row = db.get(SystemSetting, "general")
    return ConfigInput.model_validate(row.value if row else dict(site_name="TripKit", generation_enabled=True, max_days=14)).model_dump()


@router.get("/integrations")
def integrations(user=Depends(require("config.manage"))):
    from app.core.config import settings
    return {"model_configured": bool(settings.llm_api_key.get_secret_value() and settings.llm_base_url),
            "model": settings.llm_model, "credentials": "服务端环境变量 LLM_API_KEY / LLM_BASE_URL，接口不返回密钥",
            "weather_provider": "Open-Meteo", "weather_auth": "公共天气接口，无需密钥"}


@router.put("/config")
def update_config(data: ConfigInput, user=Depends(require("config.manage")), db: Session = Depends(get_db)):
    row = db.get(SystemSetting, "general")
    if row:
        row.value = data.model_dump()
    else:
        db.add(SystemSetting(key="general", value=data.model_dump()))
    audit(db, user, "config_update", "general")
    commit(db)
    return data


@router.get("/audit")
def logs(user=Depends(require("audit.read")), db: Session = Depends(get_db)):
    rows = list(db.scalars(select(AuditLog).order_by(AuditLog.id.desc()).limit(300)))
    # 一次取出全部操作人，避免逐条查询造成的 N+1 延迟。
    operator_ids = {log.operator_id for log in rows if log.operator_id}
    operators = {item.id: item.username for item in db.scalars(select(User).where(User.id.in_(operator_ids)))} if operator_ids else {}
    return [{"id": log.id, "operator": operators.get(log.operator_id, "匿名"), "action": log.action, "resource": log.resource, "created_at": as_utc(log.created_at)} for log in rows]
