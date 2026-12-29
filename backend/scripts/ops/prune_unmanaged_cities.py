"""Back up and optionally remove cities without effective regional administrators.

Run from backend: venv/Scripts/python.exe scripts/ops/prune_unmanaged_cities.py
Review the candidate list and current database backup before adding --apply.
Without --apply the script only reports candidates; --apply changes the configured database.
"""
import argparse
import json
from datetime import datetime
from pathlib import Path
import runpy
import sys

root = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(root))
runpy.run_path(str(root / 'scripts' / 'run_server.py'))

import app.db.base  # noqa: E402,F401
from sqlalchemy import text  # noqa: E402
from app.db.session import SessionLocal  # noqa: E402
from app.services.city_cleanup import cleanup_unmanaged_cities, unmanaged_cities  # noqa: E402


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--apply', action='store_true')
    args = parser.parse_args()
    with SessionLocal() as db:
        if args.apply and db.bind.dialect.name == 'postgresql':
            # Keep grants and catalog stable through snapshot and deletion.
            db.execute(text('SET LOCAL lock_timeout = \'5s\''))
            db.execute(text('LOCK TABLE users, roles, role_permissions, user_roles, user_scopes, '
                            'city_regions, destinations, attractions, agent_runs IN SHARE ROW EXCLUSIVE MODE'))
        candidates = sorted(unmanaged_cities(db))
        if not args.apply:
            print(json.dumps({'cities': candidates, 'count': len(candidates)}, ensure_ascii=True))
            return
        tables = ['city_regions', 'destinations', 'attractions', 'personal_data', 'deletion_requests']
        backup = {'tables': {name: [dict(row) for row in db.execute(text('SELECT * FROM ' + name)).mappings()]
                             for name in tables}, 'cities': candidates}
        backup['catalog_exclusions'] = [dict(row) for row in db.execute(text(
            "SELECT * FROM system_settings WHERE key = 'city_catalog_exclusions'")).mappings()]
        path = root / 'backups' / ('unmanaged-cities-' + datetime.now().strftime('%Y%m%d-%H%M%S-%f') + '.json')
        path.parent.mkdir(exist_ok=True)
        path.write_text(json.dumps(backup, ensure_ascii=False, default=str, indent=2), encoding='utf-8')
        result = cleanup_unmanaged_cities(db)
        db.commit()
        print(json.dumps({**result, 'city_count': len(result['cities']), 'backup': str(path)}, ensure_ascii=True))


if __name__ == '__main__':
    main()
