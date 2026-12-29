"""Portable, schema-allowlisted business snapshots without authentication secrets."""
import base64
from datetime import date, datetime, time, UTC
from decimal import Decimal
import gzip
import hashlib
import json
from pathlib import Path
import re
from uuid import NAMESPACE_URL, uuid5
from sqlalchemy import Date, DateTime, LargeBinary, Numeric, Time, func, select, text
from app.db.session import Base
import app.db.base  # noqa: F401

EXPORT_TABLES = frozenset({
    'city_regions', 'permissions', 'roles', 'users', 'user_scopes', 'user_roles',
    'role_permissions', 'destinations', 'attractions', 'guide_documents',
    'guide_community_profiles', 'guide_comments', 'guide_likes', 'guide_view_events',
    'local_contents', 'system_settings', 'tool_scenic_evidence', 'agent_runs',
    'knowledge_sources', 'knowledge_chunks', 'knowledge_images', 'tourist_contributions',
    'destination_search_events', 'tourism_behaviors',
})
DENIED_USER_HASH = '!deployment-export-no-login'


def encode_value(column, value):
    if value is None:
        return None
    if isinstance(value, bytes):
        return base64.b64encode(value).decode('ascii')
    if isinstance(value, (datetime, date, time)):
        return value.isoformat()
    if isinstance(value, Decimal):
        return str(value)
    if hasattr(value, 'tolist'):
        return value.tolist()
    return value


def decode_value(column, value):
    if value is None:
        return None
    if isinstance(column.type, LargeBinary):
        return base64.b64decode(value, validate=True)
    if isinstance(column.type, DateTime):
        return datetime.fromisoformat(value)
    if isinstance(column.type, Date):
        return date.fromisoformat(value)
    if isinstance(column.type, Time):
        return time.fromisoformat(value)
    if isinstance(column.type, Numeric):
        return Decimal(value)
    return value


def snapshot(engine, *, secret_values=()):
    tables = {}
    with engine.connect().execution_options(isolation_level='REPEATABLE READ') as connection:
        for table in Base.metadata.sorted_tables:
            if table.name not in EXPORT_TABLES:
                continue
            query = select(table).order_by(*table.primary_key.columns)
            if table.name == 'system_settings':
                # regional_account_registry may contain provisioned credentials: never export it.
                query = query.where(table.c.key.in_(['general', 'city_catalog_exclusions']))
            if table.name == 'agent_runs':
                query = query.where(table.c.status == 'succeeded', table.c.guide_document_id.is_not(None))
            records = []
            for raw in connection.execute(query).mappings():
                row = dict(raw)
                if table.name == 'users':
                    row.update(username=f'cloud-user-{row["id"]}', email=f'user-{row["id"]}@example.invalid',
                        password_hash=DENIED_USER_HASH, avatar=None, signature=None, public_id=None)
                elif table.name == 'guide_documents':
                    row['payload'] = {k: v for k, v in row['payload'].items()
                                      if k not in ('conversationId', 'executionMetrics', 'user_input', 'user_change')}
                elif table.name == 'agent_runs':
                    row.update(thread_id=None, user_input=None, user_change=None, pending_input=None,
                               error_message=None, monitor_events=False,
                               request_key=str(uuid5(NAMESPACE_URL, f'tripkit-export-run:{row["id"]}')))
                elif table.name in ('destination_search_events', 'guide_view_events', 'tourism_behaviors'):
                    row['visitor'] = hashlib.sha256(('deployment:'+row['visitor']).encode()).hexdigest()
                    if table.name == 'tourism_behaviors':
                        row['event_key'] = hashlib.sha256(('deployment:'+row['event_key']).encode()).hexdigest()
                        row['source_id'] = None
                records.append({c.name: encode_value(c, row[c.name]) for c in table.columns})
            tables[table.name] = records
    result = dict(format='tripkit-business-data-v1', created_at=datetime.now(UTC).isoformat(),
                  notes='No original account passwords, tokens, private settings or conversation checkpoints.', tables=tables)
    packed = json.dumps(result, ensure_ascii=False, separators=(',', ':'), allow_nan=False).encode('utf-8')
    for secret in secret_values:
        if secret and len(secret) >= 12 and secret.encode('utf-8') in packed:
            raise ValueError('A configured credential was found in business content; export refused')
    if re.search(rb'\bsk-[A-Za-z0-9_.-]{16,}', packed):
        raise ValueError('An API-key-like value was found in business content; export refused')
    return packed, {name: len(rows) for name, rows in tables.items()}


def write_snapshot(engine, target, *, secret_values=()):
    packed, counts = snapshot(engine, secret_values=secret_values)
    target = Path(target)
    target.parent.mkdir(parents=True, exist_ok=True)
    # Fixed gzip timestamp makes the checksum stable for this exact snapshot.
    with target.open('wb') as raw:
        with gzip.GzipFile(fileobj=raw, mode='wb', mtime=0) as output:
            output.write(packed)
    digest = hashlib.sha256(target.read_bytes()).hexdigest()
    manifest = dict(format='tripkit-business-data-v1', sha256=digest,
                    file=target.name, bytes=target.stat().st_size, tables=counts)
    target.with_suffix('.manifest.json').write_text(json.dumps(manifest, ensure_ascii=False, indent=2)+'\n', encoding='utf-8')
    return manifest


def import_snapshot(engine, path):
    """Only import into empty application tables; repeat startup never overwrites live data."""
    path = Path(path)
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    manifest = json.loads(path.with_suffix('.manifest.json').read_text(encoding='utf-8'))
    if digest != manifest['sha256']:
        raise ValueError('Business data checksum mismatch')
    with gzip.open(path, 'rb') as stream:
        raw = stream.read(256*1024*1024+1)
    if len(raw) > 256*1024*1024:
        raise ValueError('Business snapshot exceeds the import limit')
    package = json.loads(raw)
    if package.get('format') != 'tripkit-business-data-v1' or set(package['tables']) != EXPORT_TABLES:
        raise ValueError('Unsupported business snapshot tables/format')
    data = package['tables']
    if {name: len(rows) for name, rows in data.items()} != manifest['tables']:
        raise ValueError('Business snapshot count mismatch')
    marker = Base.metadata.tables['system_settings']
    with engine.begin() as connection:
        connection.execute(text("SELECT pg_advisory_xact_lock(hashtext('tripkit_cloud_bootstrap'))"))
        existing = connection.scalar(select(marker.c.value).where(marker.c.key == 'deployment_data_import'))
        if existing:
            if existing.get('sha256') != digest:
                raise ValueError('Different snapshot already imported; refusing to overwrite live data')
            return False
        for table in Base.metadata.sorted_tables:
            if table.name in EXPORT_TABLES and connection.scalar(select(table).limit(1)) is not None:
                raise ValueError('Application data already exists; import requires an empty database')
        for table in Base.metadata.sorted_tables:
            if table.name not in EXPORT_TABLES:
                continue
            rows = data[table.name]
            if any(set(row) != set(table.columns.keys()) for row in rows):
                raise ValueError('Business snapshot columns differ from the current schema')
            if table.name == 'users' and any(row['password_hash'] != DENIED_USER_HASH for row in rows):
                raise ValueError('Deployment snapshot must not contain usable account passwords')
            if rows:
                decoded = [{c.name: decode_value(c, row[c.name]) for c in table.columns} for row in rows]
                for start in range(0, len(decoded), 100):
                    connection.execute(table.insert(), decoded[start:start+100])
            if 'id' in table.c:
                sequence = connection.scalar(text('SELECT pg_get_serial_sequence(:table, :column)'),
                                             {'table': table.name, 'column': 'id'})
                if sequence:
                    maximum = connection.scalar(select(func.max(table.c.id)))
                    connection.execute(text('SELECT setval(CAST(:seq AS regclass), :value, :used)'),
                                       {'seq': sequence, 'value': maximum or 1, 'used': maximum is not None})
        connection.execute(marker.insert().values(key='deployment_data_import',
            value=dict(sha256=digest, tables=manifest['tables'], imported_at=datetime.now(UTC).isoformat())))
    return True
