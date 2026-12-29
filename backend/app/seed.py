"""Explicit opt-in local demo setup: python -m app.seed --demo."""
import sys
from sqlalchemy import select
from app.db.session import Base, engine, SessionLocal
from app.db.upgrades import upgrade_dashboard_schema, upgrade_agent_schema, upgrade_identity_schema, upgrade_destination_workflow_schema
import app.db.base  # noqa: F401
from app.models.user import User
from app.models.role import Role
from app.models.permission import Permission
from app.models.destination import Destination
from app.models.access import UserScope, GuideDocument
from app.rbac import PERMISSIONS, DEFAULT_ROLES
from app.core.security import hash_password


def seed(db, demo=False):
    added_codes = set()
    for code, (name, resource) in PERMISSIONS.items():
        if not db.scalar(select(Permission).where(Permission.code == code)):
            db.add(Permission(code=code, name=name, resource=resource))
            added_codes.add(code)
    db.flush()
    catalog = {p.code: p for p in db.scalars(select(Permission))}
    for code, (name, description, codes) in DEFAULT_ROLES.items():
        role = db.scalar(select(Role).where(Role.code == code))
        if not role:
            db.add(Role(code=code, name=name, description=description, permissions=[catalog[c] for c in codes]))
        else:
            # Add only newly introduced capabilities; preserve existing administrator edits.
            role.permissions.extend(catalog[c] for c in codes if c in added_codes)
            role.name, role.description = name, description
    db.flush()
    if demo:
        for username, role, region in [("admin", "super_admin", ""), ("local", "tourism_admin", "杭州"), ("traveler", "user", ""), ("other", "user", "")]:
            if not db.scalar(select(User).where(User.username == username)):
                user = User(username=username, email=f"{username}@tripkit.example", password_hash=hash_password("TripKit@2026"), roles=[db.scalar(select(Role).where(Role.code == role))])
                db.add(user)
                db.flush()
                db.add(UserScope(user_id=user.id, region=region))
        if not db.scalar(select(Destination)):
            db.add_all([Destination(name="西湖风景区", city="杭州", province="浙江", country="中国", description="沿湖漫步，探索杭州的山水与人文。"), Destination(name="成都城市漫游", city="成都", province="四川", country="中国", description="感受蜀地文化与市井美食。")])
        if not db.scalar(select(GuideDocument)):
            owner = db.scalar(select(User).where(User.username == "traveler"))
            for city, status in [("杭州", "pending"), ("成都", "pending"), ("杭州", "draft")]:
                # Review examples intentionally do not pretend to be generated itineraries.
                payload = {"title": city + "三日慢旅行", "requirements": {"destination": city, "days": 3}, "days": [{"title": "城市探索", "stops": []}], "source": "example"}
                doc = GuideDocument(owner_id=owner.id, title=payload["title"], region=city, status=status, payload=payload)
                db.add(doc)
                db.flush()
    from app.services.regions import seed_catalog, initialize_identities
    seed_catalog(db)
    initialize_identities(db)
    db.commit()


if __name__ == "__main__":
    demo = "--demo" in sys.argv
    if demo and not str(engine.url).startswith("sqlite"):
        raise SystemExit("Demo accounts are only permitted in an explicitly selected local SQLite database.")
    Base.metadata.create_all(engine)
    upgrade_identity_schema(engine)
    upgrade_dashboard_schema(engine)
    upgrade_agent_schema(engine)
    upgrade_destination_workflow_schema(engine)
    with SessionLocal() as db:
        seed(db, demo)
    print("RBAC initialized" + ("; local demo accounts: admin / local / traveler / other (password: TripKit@2026)" if demo else ""))
