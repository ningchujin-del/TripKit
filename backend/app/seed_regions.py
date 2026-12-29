"""Explicit catalog/account provisioning. Never resets an existing account or city grant."""
import argparse
import json
import secrets
from pathlib import Path
from sqlalchemy import select
from app.db.session import Base, engine, SessionLocal
import app.db.base  # noqa: F401
from app.models.destination import Destination
from app.models.user import User
from app.models.role import Role
from app.models.access import UserScope, SystemSetting
from app.models.audit_log import AuditLog
from app.services.capitals import CAPITALS
from app.core.security import hash_password
from app.seed import seed
from app.services.regions import excluded_catalog_cities


def provision(db, admins=False):
    seed(db)
    role = db.scalar(select(Role).where(Role.code == 'tourism_admin'))
    registry = db.get(SystemSetting, 'regional_account_registry')
    assignments = dict(registry.value) if registry else {}
    created, accounts = 0, []
    excluded = excluded_catalog_cities(db)
    for city, province, code, _, description in CAPITALS:
        if city in excluded:
            continue
        if not db.scalar(select(Destination).where(Destination.name == city, Destination.city == city)):
            db.add(Destination(name=city, country='中国', province=province, city=city, description=description))
            created += 1
        if not admins:
            continue
        # Stable username takes precedence, so subsequent runs never undo reassignment.
        username = 'local_' + code
        existing = db.scalar(select(User).where(User.username == assignments.get(city, username)))
        if not existing:
            existing = db.scalar(select(User).join(UserScope).join(User.roles).where(
                UserScope.region == city, Role.code == 'tourism_admin', User.status == 'active').order_by(User.id))
        if existing:
            if not any(r.code == 'tourism_admin' for r in existing.roles):
                raise ValueError(f'Reserved regional username collision: {existing.username}')
            assignments[city] = existing.username
            accounts.append(dict(city=city, username=existing.username, existing=True))
            continue
        password = secrets.token_urlsafe(15)
        user = User(username=username, email=username+'@tripkit.example', password_hash=hash_password(password), roles=[role])
        db.add(user)
        db.flush()
        db.add(UserScope(user_id=user.id, region=city))
        db.add(AuditLog(action='regional_account_provision', resource=f'user:{user.id};city:{city}'))
        accounts.append(dict(city=city, username=username, initial_password=password, existing=False))
        assignments[city] = username
    if admins:
        if registry:
            registry.value = assignments
        else:
            db.add(SystemSetting(key='regional_account_registry', value=assignments))
    db.flush()
    return created, accounts


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--admins', action='store_true', help='Create missing regional administrators in local demo SQLite only')
    args = parser.parse_args()
    if args.admins and (engine.dialect.name != 'sqlite' or Path(engine.url.database or '').name != 'tripkit-demo.db'):
        raise SystemExit('Account provisioning requires the explicitly selected local tripkit-demo.db database.')
    Base.metadata.create_all(engine)
    from app.db.upgrades import upgrade_identity_schema, upgrade_destination_workflow_schema
    upgrade_identity_schema(engine)
    upgrade_destination_workflow_schema(engine)
    with SessionLocal() as db:
        count, accounts = provision(db, args.admins)
        if args.admins:
            target = Path(__file__).resolve().parents[1] / 'private' / 'regional-accounts.json'
            target.parent.mkdir(parents=True, exist_ok=True)
            previous = json.loads(target.read_text(encoding='utf-8')) if target.exists() else []
            previous_by_name = {a['username']: a for a in previous}
            # Preserve initial credentials across idempotent runs, never print them to logs.
            target.write_text(json.dumps([previous_by_name.get(a['username'], a) if a['existing'] else a for a in accounts], ensure_ascii=False, indent=2), encoding='utf-8')
        db.commit()
        print(f'Catalog ready: {len(CAPITALS)} administrative centres; {count} destinations added; {sum(not a["existing"] for a in accounts)} accounts added.')
        if args.admins:
            print('Initial credentials saved to backend/private/regional-accounts.json; existing passwords and city grants preserved.')


if __name__ == '__main__':
    main()
