import secrets
from datetime import UTC, datetime, timedelta
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.security import HTTPAuthorizationCredentials
from sqlalchemy import select, or_
from sqlalchemy.orm import Session
from sqlalchemy.exc import IntegrityError
from app.db.session import get_db
from app.core.security import hash_password, verify_password, token_hash
from app.models.user import User, RefreshToken
from app.models.access import PersonalData
from app.models.role import Role
from app.rbac import current_user, bearer, audit, user_json
from app.schemas.access import Login, Register, ProfileInput, AccountInput, PasswordInput
from app.services.regions import get_city, generate_public_id
from app.core.http_security import RateLimiter

router = APIRouter(prefix="/api/auth", tags=["authentication"])
# Single-process development limiter. Use a shared rate limiter for multi-worker deployments.
attempts = RateLimiter()
dummy_hash = hash_password(secrets.token_urlsafe(24))


def throttle(request, bucket):
    key = (bucket, request.client.host if request.client else "unknown")
    if not attempts.allow(key, 6 if bucket == "register" else 12):
        raise HTTPException(429, "操作过于频繁，请稍后重试")


@router.post("/register", status_code=201)
def register(data: Register, request: Request, db: Session = Depends(get_db)):
    throttle(request, "register")
    role = db.scalar(select(Role).where(Role.code == "user"))
    if not role:
        raise HTTPException(503, "账号注册暂未开放，请联系管理员")
    # Public registration cannot select roles, regions or account status.
    city = get_city(db, data.city, data.province, require_plate=True)
    user = User(username=data.username, email=data.email, password_hash=hash_password(data.password), roles=[role],
                home_city=city.city, home_province=city.province, public_id=generate_public_id(db, city.city))
    db.add(user)
    try:
        db.flush()
        audit(db, user, "register", f"user:{user.id}")
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "用户名或邮箱已存在")
    return {"id": user.id, "username": user.username, "message": "注册成功，请登录"}


@router.post("/login")
def login(data: Login, request: Request, db: Session = Depends(get_db)):
    throttle(request, "login")
    user = db.scalar(select(User).where(User.username == data.username))
    valid = verify_password(data.password, user.password_hash if user else dummy_hash)
    if not user or not valid or user.status != "active":
        audit(db, None, "login_failed", "authentication")
        db.commit()
        raise HTTPException(401, "账号或密码错误，或账号已停用")
    token = secrets.token_urlsafe(48)
    db.add(RefreshToken(user_id=user.id, token_hash=token_hash(token), expires_at=datetime.now(UTC) + timedelta(hours=8)))
    audit(db, user, "login", f"user:{user.id}")
    db.commit()
    return {"access_token": token, "token_type": "bearer", "expires_in": 28800, "user": user_json(db, user)}


@router.get("/me")
def me(user: User = Depends(current_user), db: Session = Depends(get_db)):
    return user_json(db, user)


@router.get("/profile")
def profile(user=Depends(current_user), db: Session = Depends(get_db)):
    row = db.get(PersonalData, user.id)
    values = row.preferences if row else {}
    return ProfileInput(email=user.email, **{k: v for k, v in values.items() if k != "email"}).model_dump()


@router.put("/profile")
def update_profile(data: ProfileInput, user=Depends(current_user), db: Session = Depends(get_db)):
    # All account-owned settings serialize on the same user, including the first insert.
    db.scalar(select(User.id).where(User.id == user.id).with_for_update())
    row = db.get(PersonalData, user.id, populate_existing=True)
    if not row:
        row = PersonalData(user_id=user.id)
        db.add(row)
    row.preferences = data.model_dump(exclude={"email"})
    user.email = data.email
    audit(db, user, "profile_update", f"user:{user.id}")
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "邮箱已被使用")
    return data


@router.get('/account')
def account(user=Depends(current_user), db: Session = Depends(get_db)):
    return user_json(db, user)


def apply_account(db, target, data):
    city = get_city(db, data.city, data.province, require_plate=True)
    if db.scalar(select(User.id).where(User.id != target.id, or_(User.username == data.username, User.email == data.email))):
        raise HTTPException(409, '用户名或邮箱已存在')
    public_id = target.public_id or generate_public_id(db, city.city)
    target.username, target.email = data.username, data.email
    target.home_city, target.home_province = city.city, city.province
    target.avatar, target.signature = data.avatar, data.signature
    # Public account ID is an immutable identity, unrelated to resource primary keys.
    target.public_id = public_id


@router.put('/account')
def update_account(data: AccountInput, user=Depends(current_user), db: Session = Depends(get_db)):
    apply_account(db, user, data)
    audit(db, user, 'account_profile_update', f'user:{user.id}')
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, '用户名、邮箱或账号编号已存在，请重试')
    return user_json(db, user)


@router.put('/password')
def change_password(data: PasswordInput, user=Depends(current_user), db: Session = Depends(get_db)):
    if not verify_password(data.current_password, user.password_hash):
        raise HTTPException(422, '当前密码不正确')
    user.password_hash = hash_password(data.password)
    for session in db.scalars(select(RefreshToken).where(RefreshToken.user_id == user.id, RefreshToken.revoked_at.is_(None))):
        session.revoked_at = datetime.now(UTC)
    audit(db, user, 'password_update', f'user:{user.id}')
    db.commit()
    return {'message': '密码已修改，请重新登录', 'reauthenticate': True}


@router.post("/logout")
def logout(user: User = Depends(current_user), credentials: HTTPAuthorizationCredentials = Depends(bearer), db: Session = Depends(get_db)):
    session = db.scalar(select(RefreshToken).where(RefreshToken.token_hash == token_hash(credentials.credentials)))
    session.revoked_at = datetime.now(UTC)
    audit(db, user, "logout", f"user:{user.id}")
    db.commit()
    return {"ok": True}
