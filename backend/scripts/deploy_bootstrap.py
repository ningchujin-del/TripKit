"""One-shot cloud initialization: schema -> sanitized business data -> NEW cloud admin."""
import os
from pathlib import Path
import re
import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from sqlalchemy import select, text  # noqa: E402
from app.db.session import Base, engine, SessionLocal  # noqa: E402
import app.db.base  # noqa: E402,F401
from app.db.deployment_data import import_snapshot  # noqa: E402
from app.core.security import hash_password  # noqa: E402
from app.models.user import User  # noqa: E402
from app.models.role import Role  # noqa: E402
from app.models.access import SystemSetting  # noqa: E402
from app.seed import seed  # noqa: E402


def main():
    username = os.environ.get('BOOTSTRAP_ADMIN_USER', 'cloud-admin')
    password = os.environ.get('BOOTSTRAP_ADMIN_PASSWORD', '')
    email = os.environ.get('BOOTSTRAP_ADMIN_EMAIL', 'admin@example.invalid')
    if not re.fullmatch(r'[\w.@-]{2,50}', username) or not 16 <= len(password) <= 128:
        raise ValueError('Set a valid bootstrap username and a NEW password of at least 16 characters')
    with engine.connect() as connection:
        if not connection.scalar(text("SELECT 1 FROM pg_extension WHERE extname='vector'")):
            raise ValueError('pgvector was not initialized in PostgreSQL')
    Base.metadata.create_all(engine)
    if os.environ.get('DEPLOY_IMPORT_DATA', 'true').lower() == 'true':
        path = Path(os.environ.get('DEPLOY_DATA_PATH', '/bootstrap/business-data.json.gz'))
        if not path.is_file():
            raise ValueError('Deployment data package is missing; export it or explicitly set IMPORT_DATA=false')
        imported = import_snapshot(engine, path)
        print('Business snapshot imported.' if imported else 'Business snapshot already imported; data preserved.')
    with SessionLocal() as db:
        seed(db)
        # Do not replay the initial password on restarts after a user changed it.
        marker = db.get(SystemSetting, 'deployment_admin')
        if not marker:
            if db.scalar(select(User.id).where(User.username == username)):
                raise ValueError('Bootstrap username exists; choose a different cloud admin name')
            role = db.scalar(select(Role).where(Role.code == 'super_admin'))
            db.add(User(username=username, email=email, password_hash=hash_password(password),
                        status='active', roles=[role]))
            db.add(SystemSetting(key='deployment_admin', value={'username': username}))
            db.commit()
            print('Cloud administrator initialized; password was not printed.')
        else:
            print('Cloud administrator already initialized; password unchanged.')


if __name__ == '__main__':
    main()
