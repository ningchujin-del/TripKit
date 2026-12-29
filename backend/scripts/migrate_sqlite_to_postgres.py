"""One-time, backed-up import into an unused PostgreSQL installation.

Preserves source IDs, JSON, timestamps and existing target destinations/attractions.
Refuses a target containing users or business activity instead of overwriting it.
Credentials come only from backend/.env (or the DATABASE_URL environment variable).
"""
import argparse
from datetime import UTC, datetime
from decimal import Decimal
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import create_engine, delete, func, inspect, select, text, update
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.security import hash_password, verify_password
from app.db.session import Base
import app.db.base  # noqa: F401
from app.models.audit_log import AuditLog
from app.models.role import Role, user_roles
from app.models.user import RefreshToken, User


def canonical(value):
    if isinstance(value, datetime):
        return value.replace(tzinfo=UTC).isoformat() if value.tzinfo is None else value.astimezone(UTC).isoformat()
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, dict):
        return {k: canonical(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [canonical(v) for v in value]
    return value


def typed_row(row):
    return {k: v.replace(tzinfo=UTC) if isinstance(v, datetime) and v.tzinfo is None else v
            for k, v in row.items()}


def preserve_catalog(source, target):
    """Keep target tourism records without colliding with source identifiers."""
    extra = {'destinations': [], 'attractions': []}
    destination_map = {}
    for name in extra:
        known = source[name]
        next_id = max([r['id'] for r in known + target[name]], default=0) + 1
        for old in target[name]:
            row = dict(old)
            if name == 'attractions':
                row['destination_id'] = destination_map[row['destination_id']]
            match = next((r for r in known + extra[name]
                          if {k: v for k, v in r.items() if k != 'id'} ==
                          {k: v for k, v in row.items() if k != 'id'}), None)
            if match:
                new_id = match['id']
            else:
                new_id = next_id
                next_id += 1
                row['id'] = new_id
                extra[name].append(row)
            if name == 'destinations':
                destination_map[old['id']] = new_id
    return extra


def snapshot_sqlite(source, backup):
    with sqlite3.connect(source) as original, sqlite3.connect(backup) as copy:
        original.backup(copy)
        if copy.execute('PRAGMA integrity_check').fetchone()[0] != 'ok':
            raise RuntimeError('SQLite integrity check failed')
        if copy.execute('PRAGMA foreign_key_check').fetchall():
            raise RuntimeError('SQLite contains invalid foreign keys; migration stopped')


def backup_postgres(engine, folder, pg_dump):
    url = engine.url
    env = os.environ.copy()
    env['PGPASSWORD'] = url.password or ''
    command = [pg_dump, '--host', url.host or 'localhost', '--port', str(url.port or 5432),
               '--username', url.username or 'postgres', '--dbname', url.database,
               '--format=custom', '--file', str(folder / 'postgres-before.dump')]
    result = subprocess.run(command, env=env, capture_output=True)
    if result.returncode:
        # Do not print connection strings, credentials or table data from tool errors.
        raise RuntimeError('PostgreSQL backup failed; target has not been changed')


def migrate(source_file, backup_dir, pg_dump):
    target = create_engine(settings.database_url, pool_pre_ping=True)
    if target.dialect.name != 'postgresql':
        raise RuntimeError('DATABASE_URL must select PostgreSQL')
    if not source_file.is_file():
        raise RuntimeError('Source SQLite file does not exist')
    backup_dir.mkdir(parents=True, exist_ok=False)
    source_backup = backup_dir / source_file.name
    snapshot_sqlite(source_file, source_backup)
    backup_postgres(target, backup_dir, pg_dump)
    source = create_engine(f'sqlite:///{source_backup.as_posix()}')
    tables = list(Base.metadata.sorted_tables)
    with source.connect() as connection:
        rows = {table.name: [typed_row(dict(r)) for r in connection.execute(select(table)).mappings()]
                for table in tables}
    if any(r['status'] in ('pending', 'running') for r in rows['agent_runs']):
        raise RuntimeError('Source contains active agent runs; wait for completion first')
    Base.metadata.create_all(target)
    with target.begin() as connection:
        connection.execute(text("SET LOCAL TIME ZONE 'UTC'"))
        connection.execute(text('SELECT pg_advisory_xact_lock(720261021)'))
        identifiers = ', '.join(connection.dialect.identifier_preparer.quote(t.name) for t in tables)
        connection.execute(text(f'LOCK TABLE {identifiers} IN ACCESS EXCLUSIVE MODE'))
        existing = {table.name: [dict(r) for r in connection.execute(select(table)).mappings()]
                    for table in tables}
        allowed = {'roles', 'permissions', 'role_permissions', 'destinations', 'attractions'}
        if any(data for name, data in existing.items() if name not in allowed):
            raise RuntimeError('Target contains business data; refusing overwrite')
        unknown = set(inspect(connection).get_table_names()) - set(existing) - {'alembic_version'}
        if unknown:
            raise RuntimeError('Target contains unrecognized tables; refusing migration')
        for name in ('roles', 'permissions'):
            if not {r['code'] for r in existing[name]} <= {r['code'] for r in rows[name]}:
                raise RuntimeError('Target has additional custom roles/permissions; refusing overwrite')
        extra = preserve_catalog(rows, existing)
        for table in reversed(tables):
            if existing[table.name]:
                connection.execute(delete(table))
        for table in tables:
            data = rows[table.name] + extra.get(table.name, [])
            if data:
                connection.execute(table.insert(), data)
            expected = {tuple(r[k.name] for k in table.primary_key): canonical(r) for r in data}
            actual = {tuple(r[k.name] for k in table.primary_key): canonical(dict(r))
                      for r in connection.execute(select(table)).mappings()}
            if expected != actual:
                raise RuntimeError(f'Content validation failed: {table.name}; transaction rolled back')
            if 'id' in table.c and table.c.id.primary_key:
                sequence = connection.execute(text('SELECT pg_get_serial_sequence(:table, :column)'),
                                              {'table': table.name, 'column': 'id'}).scalar()
                if sequence:
                    maximum = connection.scalar(select(func.max(table.c.id))) or 0
                    connection.execute(text('SELECT setval(CAST(:sequence AS regclass), :value, :called)'),
                                       {'sequence': sequence, 'value': max(1, maximum), 'called': maximum > 0})
        # Passwords are salted independently, and previous admin sessions are revoked.
        with Session(bind=connection) as db:
            administrators = list(db.scalars(select(User).join(user_roles).join(Role).where(
                Role.code.in_(['super_admin', 'tourism_admin', 'SUPER_ADMIN', 'LOCAL_ADMIN'])
            ).distinct()))
            now = datetime.now(UTC)
            for user in administrators:
                user.password_hash = hash_password('admin')
                db.add(AuditLog(operator_id=None, action='admin_password_reset', resource=f'user:{user.id}'))
            ids = [u.id for u in administrators]
            if ids:
                db.execute(update(RefreshToken).where(RefreshToken.user_id.in_(ids), RefreshToken.revoked_at.is_(None))
                           .values(revoked_at=now))
            db.add(AuditLog(operator_id=None, action='database_migration', resource='sqlite_to_postgresql'))
            db.flush()
            if not all(verify_password('admin', u.password_hash) for u in administrators):
                raise RuntimeError('Administrator password verification failed')
            usernames = [u.username for u in administrators]
        counts = {t.name: connection.scalar(select(func.count()).select_from(t)) for t in tables}
    report = {'completed_at': datetime.now(UTC).isoformat(), 'database': target.url.database,
              'source_counts': {k: len(v) for k, v in rows.items()}, 'target_counts': counts,
              'preserved_target_records': {k: len(v) for k, v in extra.items()},
              'admin_password_reset_count': len(usernames), 'admin_usernames': usernames,
              'validation': 'All imported source rows compared by primary key and full column contents; foreign keys enforced.'}
    (backup_dir / 'migration-report.json').write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    account_file = Path(__file__).resolve().parents[1] / 'private/regional-accounts.json'
    if account_file.exists():
        shutil.copy2(account_file, backup_dir / account_file.name)
        accounts = json.loads(account_file.read_text(encoding='utf-8-sig'))
        for account in accounts:
            if account.get('username') in usernames:
                account['initial_password'] = 'admin'
        account_file.write_text(json.dumps(accounts, ensure_ascii=False, indent=2), encoding='utf-8')
    source.dispose()
    target.dispose()
    print(json.dumps({'status': 'migrated', 'counts': counts, 'admins_reset': len(usernames),
                      'backup_directory': str(backup_dir)}, ensure_ascii=True))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source', type=Path, required=True)
    parser.add_argument('--backup-dir', type=Path, required=True)
    parser.add_argument('--pg-dump', default=shutil.which('pg_dump'))
    parser.add_argument('--apply', action='store_true', required=True)
    args = parser.parse_args()
    if not args.pg_dump:
        parser.error('pg_dump is required for the mandatory PostgreSQL backup')
    try:
        migrate(args.source.resolve(), args.backup_dir.resolve(), args.pg_dump)
    except Exception as error:
        print(f'Migration stopped: {type(error).__name__}. Check prerequisites; database credentials are omitted.', file=sys.stderr)
        # The local error type is sufficient; avoid SQLAlchemy exceptions that embed data.
        if isinstance(error, RuntimeError):
            print(str(error), file=sys.stderr)
        raise SystemExit(1)


if __name__ == '__main__':
    main()
