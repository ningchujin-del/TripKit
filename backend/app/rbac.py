from datetime import UTC, datetime
from fastapi import Depends, HTTPException
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select
from sqlalchemy.orm import Session, defer
from app.db.session import get_db
from app.models.user import User, RefreshToken
from app.models.access import UserScope
from app.models.audit_log import AuditLog
from app.core.security import token_hash

PERMISSIONS = {
    "public.read": ("浏览公开内容", "公开内容"),
    "dashboard.view": ("浏览公开数据大屏", "公开内容"),
    "plan.generate": ("生成攻略", "个人旅行"),
    "plan.own": ("管理自己的攻略", "个人旅行"),
    "personal.manage": ("收藏与浏览历史", "个人旅行"),
    "profile.manage": ("管理个人资料与旅行偏好", "个人旅行"),
    "community.upload": ("上传与管理自己的社区攻略", "旅行社区"),
    "community.interact": ("点赞与评论公开攻略", "旅行社区"),
    "destination.manage": ("管理地区目的地", "内容运营"),
    "attraction.manage": ("管理地区景点", "内容运营"),
    "local_content.manage": ("维护地区推荐、公告和路线", "内容运营"),
    "review.manage": ("审核地区攻略", "内容运营"),
    "stats.read": ("查看地区运营统计", "内容运营"),
    "agent.read": ("查看地区智能体记录", "内容运营"),
    "deletion.request": ("申请删除授权范围内的资源", "内容运营"),
    "deletion.approve": ("审批资源删除申请", "系统管理"),
    "user.manage": ("管理用户及其角色", "系统管理"),
    "region.manage": ("分配地区管理员管辖城市", "系统管理"),
    "role.manage": ("管理角色与权限", "系统管理"),
    "config.manage": ("管理系统配置", "系统管理"),
    "audit.read": ("查看操作日志", "系统管理"),
    "scope.all": ("跨地区资源访问", "系统管理"),
}
DEFAULT_ROLES = {
    "guest": ("游客", "无需登录，浏览首页、大屏与公开旅游信息，搜索城市景点并注册登录", ["public.read", "dashboard.view"]),
    "user": ("普通用户", "个性化 AI 规划、查看多智能体过程、编辑保存行程、收藏历史与个人偏好", ["public.read", "dashboard.view", "plan.generate", "plan.own", "personal.manage", "profile.manage", "community.upload", "community.interact"]),
    "tourism_admin": ("地方管理员", "管理授权地区的目的地、景点、推荐公告与路线，审核本地攻略并查看地区统计及智能体运行记录", ["public.read", "dashboard.view", "destination.manage", "attraction.manage", "local_content.manage", "review.manage", "stats.read", "agent.read", "deletion.request"]),
    "super_admin": ("系统管理员", "全平台用户、角色、地区授权、统计报表、智能体监控、模型配置与安全审计", list(PERMISSIONS)),
}
ROLE_KEYS = {"guest": "GUEST", "user": "USER", "tourism_admin": "LOCAL_ADMIN", "super_admin": "SUPER_ADMIN"}
bearer = HTTPBearer(auto_error=False)


def as_utc(value: datetime):
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


def permissions(user: User) -> set[str]:
    return {p.code for role in user.roles for p in role.permissions}


def current_user(credentials: HTTPAuthorizationCredentials | None = Depends(bearer), db: Session = Depends(get_db)) -> User:
    if not credentials:
        raise HTTPException(401, "请先登录")
    session = db.scalar(select(RefreshToken).where(RefreshToken.token_hash == token_hash(credentials.credentials)))
    if not session or session.revoked_at or as_utc(session.expires_at) <= datetime.now(UTC):
        raise HTTPException(401, "登录已失效，请重新登录")
    user = db.get(User, session.user_id, options=[defer(User.avatar)])
    if not user or user.status != "active":
        raise HTTPException(401, "账号已停用")
    return user


def require(code: str):
    def check(user: User = Depends(current_user)) -> User:
        if code not in permissions(user):
            raise HTTPException(403, "没有执行此操作的权限")
        return user
    return check


def region_for(db: Session, user: User) -> str | None:
    scope = db.get(UserScope, user.id)
    return scope.region if scope else None


def check_region(db: Session, user: User, region: str):
    if "scope.all" not in permissions(user) and (not region_for(db, user) or region_for(db, user) != region):
        raise HTTPException(403, "此资源不在你的授权地区范围内")


def lock_user_administration(db):
    # One common lock serializes access edits and deletes, including last-admin checks.
    from app.models.role import Role
    db.scalar(select(Role.id).where(Role.code == 'super_admin').with_for_update())


def check_account_scope(db, actor, target):
    check_region(db, actor, region_for(db, target) or target.home_city or '')


def audit(db: Session, user: User | None, action: str, resource: str):
    db.add(AuditLog(operator_id=user.id if user else None, action=action, resource=resource[:100]))


def user_json(db: Session, user: User):
    from app.services.account_media import display_avatar
    return {"id": user.id, "username": user.username, "email": user.email, "status": user.status,
            "public_id": user.public_id, "home_province": user.home_province or '', "home_city": user.home_city or '',
            "avatar": display_avatar(user.avatar), "signature": user.signature or '',
            "roles": [{"id": r.id, "name": r.name, "code": r.code, "key": ROLE_KEYS.get(r.code, r.code.upper())} for r in user.roles],
            "permissions": sorted(permissions(user)), "region": region_for(db, user), "created_at": as_utc(user.created_at)}
