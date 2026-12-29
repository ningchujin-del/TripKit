"""Idempotent active-schema upgrades and explicit, guarded legacy retirement.

Retirement is intentionally not run by application startup: the maintenance
command backs up the database first, and refuses to discard populated tables.
"""
import json
from sqlalchemy import inspect, text

# Child tables precede their parents. Never use DROP ... CASCADE here.
EMPTY_RETIRED_TABLES = (
    'plan_reviews', 'itinerary_items', 'itineraries', 'travel_plans',
    'workflow_records', 'notifications', 'destination_daily_stats',
    'dashboard_daily_stats', 'alembic_version',
)
MERGED_TABLES = ('travel_preferences', 'favorites')

OPTIMIZED_TABLES = (
    'agent_runs', 'agent_run_events', 'agent_execution_logs', 'guide_documents',
    'knowledge_sources', 'knowledge_images',
)

# Every removed B-tree is a non-unique leading prefix of a retained index.
REDUNDANT_INDEXES = {
    'ix_agent_run_events_run_id': ('agent_run_events', 'run_id'),
    'ix_agent_execution_logs_run_id': ('agent_execution_logs', 'run_id'),
    'ix_knowledge_chunks_source_id': ('knowledge_chunks', 'source_id'),
    'ix_knowledge_images_source_id': ('knowledge_images', 'source_id'),
    'ix_knowledge_sources_status': ('knowledge_sources', 'status'),
    'ix_knowledge_images_status': ('knowledge_images', 'status'),
    'ix_guide_documents_status': ('guide_documents', 'status'),
}


def upgrade_optimized_schema(engine):
    """Only additive changes on startup; never drop user records or tables."""
    import app.db.base  # noqa: F401
    from app.db.session import Base
    with engine.begin() as connection:
        tables = set(inspect(connection).get_table_names())
        if 'personal_data' in tables:
            columns = {c['name'] for c in inspect(connection).get_columns('personal_data')}
            if 'preferences' not in columns:
                connection.execute(text(
                    "ALTER TABLE personal_data ADD COLUMN preferences JSON NOT NULL DEFAULT '{}'"))
        for name in OPTIMIZED_TABLES:
            if name in tables:
                for index in Base.metadata.tables[name].indexes:
                    index.create(connection, checkfirst=True)


def inspect_retirement(connection):
    tables = set(inspect(connection).get_table_names())
    counts = {name: connection.scalar(text(f'SELECT count(*) FROM "{name}"'))
              for name in (*EMPTY_RETIRED_TABLES, *MERGED_TABLES) if name in tables}
    linked = 0
    if 'agent_runs' in tables and any(c['name'] == 'travel_plan_id'
            for c in inspect(connection).get_columns('agent_runs')):
        linked = connection.scalar(text('SELECT count(*) FROM agent_runs WHERE travel_plan_id IS NOT NULL'))
    return dict(tables=counts, linked_legacy_runs=linked,
                blocked=[name for name in EMPTY_RETIRED_TABLES if counts.get(name)])


def retire_legacy_schema(engine):
    """Explicit maintenance only. Caller must make a verified full backup first."""
    if engine.dialect.name != 'postgresql':
        raise RuntimeError('Schema retirement requires PostgreSQL')
    with engine.begin() as connection:
        connection.execute(text("SET LOCAL lock_timeout = '5s'"))
        connection.execute(text("SET LOCAL statement_timeout = '60s'"))
        connection.execute(text("SELECT pg_advisory_xact_lock(hashtext('tripkit_schema_optimization_v1'))"))
        tables = set(inspect(connection).get_table_names())
        names = sorted(tables & set((*EMPTY_RETIRED_TABLES, *MERGED_TABLES,
                                    'users', 'personal_data', 'agent_runs', 'admin_agent_runs')))
        if names:
            connection.execute(text('LOCK TABLE '+', '.join(f'"{n}"' for n in names)+' IN ACCESS EXCLUSIVE MODE'))
        report = inspect_retirement(connection)
        if report['blocked'] or report['linked_legacy_runs']:
            raise RuntimeError('Retired tables contain historical data or linked runs; migrate explicitly before retirement: '
                               +json.dumps(report, ensure_ascii=True))
        for name in ('agent_runs', 'admin_agent_runs'):
            if name in tables and connection.scalar(text(
                    f"SELECT count(*) FROM {name} WHERE status IN ('pending','running','queued','cancelling')")):
                raise RuntimeError('Stop active Agent work before maintenance')

        def value(raw, expected):
            raw = json.loads(raw) if isinstance(raw, str) else raw
            if not isinstance(raw, expected):
                raise RuntimeError('Malformed legacy personal data; refusing lossy merge')
            return raw

        def personal(user_id):
            connection.execute(text("INSERT INTO personal_data(user_id,favorites,recent,preferences) "
                "VALUES (:id,'[]','[]','{}') ON CONFLICT (user_id) DO NOTHING"), {'id': user_id})
            row = connection.execute(text('SELECT favorites,preferences FROM personal_data WHERE user_id=:id'),
                                     {'id': user_id}).one()
            return value(row.favorites, list), value(row.preferences, dict)

        merged_preferences = merged_favorites = 0
        if 'travel_preferences' in tables:
            # Preserve the old API's latest-per-user meaning; all old rows remain in the full backup.
            rows = connection.execute(text('SELECT DISTINCT ON (user_id) user_id,preference_json '
                'FROM travel_preferences ORDER BY user_id,id DESC')).all()
            for row in rows:
                _, current = personal(row.user_id)
                old = value(row.preference_json, dict)
                if current and current != old:
                    raise RuntimeError('Conflicting account preferences; resolve before dropping legacy preferences')
                connection.execute(text('UPDATE personal_data SET preferences=CAST(:data AS JSON) WHERE user_id=:id'),
                                   {'id': row.user_id, 'data': json.dumps(old, ensure_ascii=False)})
                merged_preferences += 1
        if 'favorites' in tables:
            aliases = {'guide': 'guide', 'attraction': 'attraction', 'destination': 'destination'}
            for row in connection.execute(text('SELECT user_id,target_type,target_id FROM favorites ORDER BY id')).all():
                kind = aliases.get(row.target_type)
                if not kind:
                    raise RuntimeError('Unmapped legacy favorite type; refusing to drop favorites')
                keys, _ = personal(row.user_id)
                key = f'{kind}:{row.target_id}'
                if key not in keys:
                    keys.append(key)
                    connection.execute(text('UPDATE personal_data SET favorites=CAST(:data AS JSON) WHERE user_id=:id'),
                                       {'id': row.user_id, 'data': json.dumps(keys)})
                merged_favorites += 1
        if 'agent_runs' in tables and any(c['name'] == 'travel_plan_id'
                for c in inspect(connection).get_columns('agent_runs')):
            connection.execute(text('ALTER TABLE agent_runs DROP COLUMN travel_plan_id'))
        dropped = []
        for name in (*EMPTY_RETIRED_TABLES, *MERGED_TABLES):
            if name in tables:
                connection.execute(text(f'DROP TABLE "{name}"'))
                dropped.append(name)
        removed_indexes = []
        for name, (table, column) in REDUNDANT_INDEXES.items():
            existing = next((i for i in inspect(connection).get_indexes(table) if i['name'] == name), None)
            if existing and not existing.get('unique') and existing['column_names'] == [column]:
                # Check another index still covers the same leading key, including unique constraints.
                indexes = inspect(connection).get_indexes(table)
                if not any(i['name'] != name and i['column_names'][:1] == [column] for i in indexes):
                    raise RuntimeError('Missing replacement index for '+name)
                connection.execute(text(f'DROP INDEX "{name}"'))
                removed_indexes.append(name)
        return dict(dropped_tables=dropped, merged_preferences=merged_preferences,
                    merged_favorites=merged_favorites, removed_indexes=removed_indexes)
