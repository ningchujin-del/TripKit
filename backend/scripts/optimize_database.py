"""Inspect legacy tables; --apply backs up, upgrades and retires empty legacy storage."""
import argparse
from datetime import datetime
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

root = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(root))
from app.db.session import engine  # noqa: E402
from app.db.optimization import inspect_retirement, retire_legacy_schema, upgrade_optimized_schema  # noqa: E402


def backup_database(folder):
    """Credentials stay in the child environment, never command arguments or output."""
    url = engine.url
    exe = shutil.which('pg_dump')
    if not exe:
        candidates = [Path(base) / 'PostgreSQL' for base in
                      (os.environ.get('ProgramFiles', 'C:/Program Files'), 'D:/Program Files')]
        executables = [p for base in candidates for p in base.glob('*/bin/pg_dump.exe')]
        exe = str(max(executables, key=lambda p: int(p.parents[1].name.split('.')[0]))) if executables else None
    if not exe:
        raise RuntimeError('Install PostgreSQL client tools or add pg_dump to PATH before applying')
    folder.mkdir(parents=True, exist_ok=False)
    env = dict(os.environ, PGHOST=url.host or '127.0.0.1', PGPORT=str(url.port or 5432),
               PGUSER=url.username or '', PGPASSWORD=url.password or '', PGDATABASE=url.database or '')
    target = folder / 'before.dump'
    subprocess.run([exe, '-Fc', '--file', str(target)], env=env, check=True, capture_output=True)
    restore = str(Path(exe).with_name('pg_restore.exe' if os.name == 'nt' else 'pg_restore'))
    subprocess.run([restore, '--list', str(target)], check=True, capture_output=True)
    return target


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--apply', action='store_true')
    args = parser.parse_args()
    if engine.dialect.name != 'postgresql':
        raise RuntimeError('PostgreSQL is required')
    with engine.connect() as connection:
        before = inspect_retirement(connection)
    if not args.apply:
        print(json.dumps(before, ensure_ascii=True))
        return
    if before['blocked'] or before['linked_legacy_runs']:
        raise RuntimeError('Historical data needs a separate migration; no changes applied')
    folder = root / 'backups' / ('database-optimization-'+datetime.now().strftime('%Y%m%d-%H%M%S-%f'))
    backup = backup_database(folder)
    upgrade_optimized_schema(engine)
    result = retire_legacy_schema(engine)
    # Refresh planner statistics after schema/index changes, without blocking VACUUM FULL.
    with engine.begin() as connection:
        from sqlalchemy import text
        for table in ('agent_runs', 'agent_run_events', 'agent_execution_logs', 'guide_documents',
                      'knowledge_sources', 'knowledge_chunks', 'knowledge_images', 'personal_data'):
            connection.execute(text(f'ANALYZE "{table}"'))
    report = dict(backup=str(backup), before=before, **result)
    (folder / 'result.json').write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps(report, ensure_ascii=True))


if __name__ == '__main__':
    main()
