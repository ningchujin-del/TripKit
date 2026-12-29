"""Explicit local-to-cloud incremental sync, preserving cloud-only records.

Packages contain account password hashes and private business data: transfer only
over authenticated SSH and store outside the public web root. Refresh tokens and
LangGraph execution checkpoints stay on their originating installation.
"""
import argparse
import gzip
import hashlib
import json
from datetime import UTC, datetime
from pathlib import Path
import re
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from sqlalchemy import JSON, Integer, UniqueConstraint, and_, func, select, text
from sqlalchemy.dialects.postgresql import insert
from app.db.session import Base, engine
import app.db.base  # noqa: F401
from app.db.deployment_data import encode_value, decode_value

MARKER = 'local_cloud_incremental_v1'
TABLES = {t.name: t for t in Base.metadata.sorted_tables if t.name != 'refresh_tokens'}
NATURAL = {
    'destinations': [('country', 'city', 'name')],
    'guide_documents': [('owner_id', 'created_at', 'region')],
    'local_contents': [('region', 'kind', 'title')],
    'agent_runs': [('user_id', 'request_key')],
    'audit_logs': [('operator_id', 'action', 'resource', 'created_at')],
    'agent_execution_logs': [('run_id', 'node_name', 'created_at')],
    'agent_run_events': [('run_id', 'event', 'created_at')],
    'guide_comments': [('guide_id', 'user_id', 'created_at')],
}


def export_package(path):
    tables = {}
    with engine.connect().execution_options(isolation_level='REPEATABLE READ') as connection:
        for name, table in TABLES.items():
            tables[name] = [{c.name: encode_value(c, row[c.name]) for c in table.c}
                for row in connection.execute(select(table).order_by(*table.primary_key)).mappings()]
    package = {'format': MARKER, 'created_at': datetime.now(UTC).isoformat(), 'tables': tables}
    path.parent.mkdir(parents=True, exist_ok=True)
    with gzip.open(path, 'wt', encoding='utf-8') as stream:
        json.dump(package, stream, ensure_ascii=False, separators=(',', ':'), allow_nan=False)
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    manifest = {'sha256': digest, 'bytes': path.stat().st_size,
        'tables': {name: len(rows) for name, rows in tables.items()}}
    path.with_suffix('.manifest.json').write_text(json.dumps(manifest, indent=2), encoding='utf-8')
    print(json.dumps(manifest, ensure_ascii=True))


def unique_keys(table):
    keys = list(NATURAL.get(table.name, []))
    keys.extend(tuple(c.name for c in constraint.columns) for constraint in table.constraints
        if isinstance(constraint, UniqueConstraint))
    keys.extend(tuple(c.name for c in index.columns) for index in table.indexes if index.unique)
    if len(table.primary_key.columns) != 1 or 'id' not in table.c:
        keys.append(tuple(c.name for c in table.primary_key))
    return list(dict.fromkeys(keys))


def key_of(row, columns):
    values = tuple(row.get(key) for key in columns)
    return values if all(value is not None and value != '' for value in values) else None


def mapped_id(maps, table, value):
    return maps.get(table, {}).get(str(value), value) if value is not None else None


def remap_fk(table, row, maps):
    row = dict(row)
    for column in table.c:
        for foreign in column.foreign_keys:
            target = foreign.column.table.name
            row[column.name] = mapped_id(maps, target, row.get(column.name))
    if table.name == 'knowledge_sources':
        for prefix, target in [('attraction:', 'attractions'), ('tourist_photo:', 'tourist_contributions')]:
            if str(row.get('source_key', '')).startswith(prefix):
                ident = row['source_key'][len(prefix):]
                row['source_key'] = prefix + str(mapped_id(maps, target, ident))
    return row


JSON_KEYS = {
    'attractionId': 'attractions', 'attraction_id': 'attractions', 'spot_id': 'attractions',
    'attraction_ids': 'attractions', 'add_attraction_ids': 'attractions', 'remove_attraction_ids': 'attractions',
    'source_id': 'knowledge_sources', 'knowledge_source_id': 'knowledge_sources', 'source_ids': 'knowledge_sources',
    'image_id': 'knowledge_images', 'chunk_id': 'knowledge_chunks', 'contribution_id': 'tourist_contributions',
    'guide_id': 'guide_documents', 'document_id': 'guide_documents',
    'agentRunId': 'agent_runs', 'run_id': 'agent_runs', 'user_id': 'users',
    'owner_id': 'users', 'created_by_id': 'users', 'managed_by_id': 'users', 'destination_id': 'destinations',
}


def remap_json(value, maps, key=''):
    if isinstance(value, dict):
        return {k: remap_json(v, maps, k) for k, v in value.items()}
    if isinstance(value, list):
        return [remap_json(item, maps, key) for item in value]
    if key in JSON_KEYS and isinstance(value, (str, int)):
        value = mapped_id(maps, JSON_KEYS[key], value)
    if isinstance(value, str):
        if key in ('content_hash', 'facts_fingerprint', 'document_hash'):
            value = maps.get('_hashes', {}).get(value, value)
        value = re.sub(r'("attraction_id"\s*:\s*)(\d+)', lambda m: m[1]+str(
            mapped_id(maps, 'attractions', int(m[2]))), value)
        value = re.sub(r'\b(KI?)(\d+)-(\d+)-v(\d+)\b',
            lambda m: f'{m[1]}{mapped_id(maps, "knowledge_sources", int(m[2]))}-{m[3]}-v{m[4]}', value)
        for prefix, target in [('db-', 'attractions'), ('attraction:', 'attractions'),
                ('guide-', 'guide_documents'), ('guide:', 'guide_documents')]:
            if re.fullmatch(re.escape(prefix)+r'\d+', value):
                value = prefix+str(mapped_id(maps, target, int(value[len(prefix):])))
        value = re.sub(r'/contributions/(\d+)', lambda m: '/contributions/'+str(
            mapped_id(maps, 'tourist_contributions', int(m[1]))), value)
    return value


def baseline_identity(name, current, baseline):
    if name == 'users':
        return current.get('username') == baseline.get('username') and current.get('email') == baseline.get('email')
    candidates = {
        'city_regions': ('city',), 'permissions': ('code',), 'roles': ('code',),
        'destinations': ('city', 'country', 'name'), 'attractions': ('identity_key',),
        'guide_documents': ('owner_id', 'region', 'created_at'),
        'knowledge_sources': ('source_key',), 'knowledge_chunks': ('source_id', 'ordinal'),
        'knowledge_images': ('source_id', 'ordinal'), 'agent_runs': ('user_id', 'started_at'),
        'tourism_behaviors': ('created_at', 'action_type'), 'destination_search_events': ('created_at', 'city'),
    }.get(name)
    def normalized(value):
        if isinstance(value, datetime):
            return value.astimezone(UTC).isoformat()
        if isinstance(value, str) and re.match(r'^\d{4}-\d{2}-\d{2}[T ]', value):
            try:
                return datetime.fromisoformat(value).astimezone(UTC).isoformat()
            except ValueError:
                pass
        return value
    return bool(candidates) and all(normalized(current.get(k)) == normalized(baseline.get(k)) for k in candidates)


def merge_package(path, baseline_path, apply):
    manifest = json.loads(path.with_suffix('.manifest.json').read_text(encoding='utf-8'))
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    if digest != manifest['sha256']:
        raise ValueError('Package checksum mismatch')
    with gzip.open(path, 'rt', encoding='utf-8') as stream:
        package = json.load(stream)
    if package['format'] != MARKER or set(package['tables']) != set(TABLES):
        raise ValueError('Unsupported package tables')
    with gzip.open(baseline_path, 'rt', encoding='utf-8') as stream:
        baseline = json.load(stream)['tables']
    settings = TABLES['system_settings']
    transaction = engine.connect()
    tx = transaction.begin()
    try:
        transaction.execute(text("SELECT pg_advisory_xact_lock(hashtext('tripkit_incremental_deploy'))"))
        saved = transaction.scalar(select(settings.c.value).where(settings.c.key == MARKER)) or {}
        maps = saved.get('maps', {})
        stats, plans, protected_keys = {}, {}, {}
        for name, table in TABLES.items():
            local = [{c.name: decode_value(c, row[c.name]) for c in table.c} for row in package['tables'][name]]
            cloud = list(transaction.execute(select(table)).mappings())
            pks = tuple(c.name for c in table.primary_key)
            existing = {tuple(row[k] for k in pks): dict(row) for row in cloud}
            protected_keys[name] = set(existing)
            bases = {tuple(row[k] for k in pks): row for row in baseline.get(name, [])}
            keys = unique_keys(table)
            indexes = {cols: {key_of(row, cols): tuple(row[k] for k in pks) for row in cloud
                if key_of(row, cols) is not None} for cols in keys}
            numbered = pks == ('id',) and isinstance(table.c.id.type, Integer)
            next_id = max([0, *[row['id'] for row in cloud], *[row['id'] for row in local]]) + 1 if numbered else None
            maps.setdefault(name, {})
            plan = []
            added = updated = skipped = 0
            for original in local:
                if name == 'system_settings' and (original['key'].startswith('deployment_') or original['key'] == MARKER):
                    skipped += 1
                    continue
                row = remap_fk(table, original, maps)
                source_pk = tuple(original[k] for k in pks)
                target = None
                if pks == ('id',) and str(original['id']) in maps[name]:
                    candidate = (maps[name][str(original['id'])],)
                    if candidate in existing:
                        target = candidate
                matches = {indexes[cols][key_of(row, cols)] for cols in keys
                    if key_of(row, cols) in indexes[cols]}
                if len(matches) > 1 or (target and matches and target not in matches):
                    raise ValueError(f'Ambiguous identity in {name}; no changes committed')
                if matches:
                    target = next(iter(matches))
                if target is None and source_pk in bases and source_pk in existing:
                    if baseline_identity(name, existing[source_pk], bases[source_pk]):
                        target = source_pk
                if target is None:
                    candidate = tuple(row[k] for k in pks)
                    if candidate not in existing:
                        target = candidate
                    elif numbered:
                        target = (next_id,)
                        next_id += 1
                    elif pks == ('id',) and isinstance(row['id'], str):
                        target = candidate
                    else:
                        target = candidate
                if pks == ('id',):
                    maps[name][str(original['id'])] = target[0]
                row.update(zip(pks, target))
                old = existing.get(target)
                if name == 'system_settings' and old:
                    row['value'] = {**old['value'], **row['value']}
                if name == 'personal_data' and old:
                    for key in ('favorites', 'recent'):
                        row[key] = list(dict.fromkeys([*old.get(key, []), *row.get(key, [])]))
                    row['preferences'] = {**old.get('preferences', {}), **row.get('preferences', {})}
                added += old is None
                updated += old is not None
                existing[target] = row
                for cols in keys:
                    if key_of(row, cols) is not None:
                        indexes[cols][key_of(row, cols)] = target
                plan.append((row, original))
            stats[name] = {'before': len(cloud), 'local': len(local), 'insert': added, 'update': updated,
                'skip': skipped, 'after': len(existing)}
            plans[name] = plan
        remapped = {name: {k: v for k, v in values.items() if str(k) != str(v)}
            for name, values in maps.items()}
        report = {'mode': 'apply' if apply else 'dry_run', 'sha256': digest, 'tables': stats,
            'remapped_ids': {k: v for k, v in remapped.items() if v}, 'cloud_rows_deleted': 0}
        if apply:
            from app.services.knowledge_facts import facts_content
            maps['_hashes'] = {}
            for row in package['tables'].get('knowledge_sources', []):
                if row.get('kind') == 'attraction' and row.get('facts'):
                    facts = remap_json(row['facts'], maps)
                    maps['_hashes'][row['content_hash']] = hashlib.sha256(facts_content(facts).encode()).hexdigest()
            for name, table in TABLES.items():
                for planned, original in plans[name]:
                    row = remap_fk(table, original, maps)
                    if name == 'system_settings':
                        row['value'] = planned['value']
                    if name == 'personal_data':
                        row['preferences'] = planned['preferences']
                    # The PK was assigned by the plan; don't map it a second time.
                    for column in table.primary_key:
                        row[column.name] = planned[column.name]
                    for column in table.c:
                        if isinstance(column.type, JSON):
                            row[column.name] = remap_json(row[column.name], maps)
                    if name == 'personal_data':
                        cloud_personal = transaction.execute(select(table).where(
                            table.c.user_id == row['user_id'])).mappings().first()
                        if cloud_personal:
                            for key in ('favorites', 'recent'):
                                row[key] = list(dict.fromkeys([*cloud_personal.get(key, []), *row.get(key, [])]))
                    if name == 'knowledge_sources' and row['kind'] == 'attraction' and row.get('facts'):
                        row['content'] = facts_content(row['facts'])
                        row['content_hash'] = hashlib.sha256(row['content'].encode()).hexdigest()
                    if name == 'knowledge_chunks':
                        row['content'] = remap_json(row['content'], maps)
                    if name == 'guide_documents' and isinstance(row.get('payload'), dict):
                        row['payload']['id'] = f'guide-{row["id"]}'
                    statement = insert(table).values(**row)
                    nonpk = {k: statement.excluded[k] for k in row if k not in table.primary_key.columns}
                    statement = (statement.on_conflict_do_update(index_elements=list(table.primary_key), set_=nonpk)
                        if nonpk else statement.on_conflict_do_nothing(index_elements=list(table.primary_key)))
                    transaction.execute(statement)
                if 'id' in table.c and isinstance(table.c.id.type, Integer):
                    sequence = transaction.scalar(text('SELECT pg_get_serial_sequence(:name, :col)'), {'name': name, 'col': 'id'})
                    if sequence:
                        maximum = transaction.scalar(select(func.max(table.c.id))) or 1
                        transaction.execute(text('SELECT setval(CAST(:seq AS regclass), :value, true)'), {'seq': sequence, 'value': maximum})
                final_keys = {tuple(row) for row in transaction.execute(select(*table.primary_key))}
                if not protected_keys[name] <= final_keys:
                    raise ValueError(f'Cloud-only rows would be lost in {name}; rolled back')
            marker = {'maps': maps, 'sha256': digest, 'updated_at': datetime.now(UTC).isoformat()}
            transaction.execute(insert(settings).values(key=MARKER, value=marker).on_conflict_do_update(
                index_elements=[settings.c.key], set_={'value': marker}))
            tx.commit()
        else:
            tx.rollback()
        print(json.dumps(report, ensure_ascii=True))
    except BaseException:
        tx.rollback()
        raise
    finally:
        transaction.close()


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('mode', choices=['export', 'dry-run', 'apply'])
    parser.add_argument('--package', type=Path, required=True)
    parser.add_argument('--baseline', type=Path)
    args = parser.parse_args()
    if args.mode == 'export':
        export_package(args.package)
    else:
        if not args.baseline:
            parser.error('--baseline is required for sync')
        merge_package(args.package, args.baseline, args.mode == 'apply')
