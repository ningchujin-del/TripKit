"""Additive compatibility upgrade for databases created before guide creation tracking."""
from sqlalchemy import inspect, text


def upgrade_retired_features(engine):
    """Remove persisted access for the retired administrator delegation feature."""
    with engine.begin() as connection:
        tables = set(inspect(connection).get_table_names())
        if 'role_permissions' in tables and 'permissions' in tables:
            connection.execute(text("DELETE FROM role_permissions WHERE permission_id IN (SELECT id FROM permissions WHERE code='task.assist')"))
        if 'permissions' in tables:
            connection.execute(text("DELETE FROM permissions WHERE code='task.assist'"))
        if 'deletion_requests' in tables:
            connection.execute(text("DELETE FROM deletion_requests WHERE resource_type='grants'"))
        if 'task_grants' in tables:
            connection.execute(text('DROP TABLE task_grants'))


def upgrade_attraction_identity_schema(engine):
    """Backfill stable identities, then enforce cross-destination city uniqueness."""
    import json
    from app.services.attraction_identity import identity_keys
    with engine.begin() as connection:
        if engine.dialect.name == 'postgresql':
            connection.execute(text('LOCK TABLE attractions IN SHARE ROW EXCLUSIVE MODE'))
        columns = {c['name'] for c in inspect(connection).get_columns('attractions')}
        for name, datatype in {'identity_key': 'VARCHAR(64)', 'poi_id': 'VARCHAR(100)',
                               'poi_identity_key': 'VARCHAR(64)'}.items():
            if name not in columns:
                connection.execute(text(f'ALTER TABLE attractions ADD COLUMN {name} {datatype}'))
        provenance = {}
        if inspect(connection).has_table('knowledge_sources'):
            for row in connection.execute(text("SELECT attraction_id, provenance FROM knowledge_sources WHERE kind='attraction' AND attraction_id IS NOT NULL")):
                value = json.loads(row.provenance) if isinstance(row.provenance, str) else row.provenance
                if isinstance(value, dict) and value.get('poi_id'):
                    provenance[row.attraction_id] = str(value['poi_id'])
        names, pois, changes = {}, {}, []
        for row in connection.execute(text('SELECT a.id,a.name,a.poi_id,a.identity_key,a.poi_identity_key,d.city FROM attractions a JOIN destinations d ON d.id=a.destination_id ORDER BY a.id')):
            poi_id = (row.poi_id or provenance.get(row.id) or '').strip() or None
            name_key, poi_key = identity_keys(row.city, row.name, poi_id)
            for key, seen in ((name_key, names), (poi_key, pois)):
                if key and key in seen:
                    # Do not silently delete or merge user data during an upgrade.
                    raise RuntimeError(f'景点记录 {seen[key]} 和 {row.id} 重复，请先处理历史重复记录')
                if key:
                    seen[key] = row.id
            if (row.identity_key, row.poi_identity_key, row.poi_id) != (name_key, poi_key, poi_id):
                changes.append(dict(id=row.id, name_key=name_key, poi_key=poi_key, poi_id=poi_id))
        if changes:
            connection.execute(text('UPDATE attractions SET identity_key=:name_key,poi_identity_key=:poi_key,poi_id=:poi_id WHERE id=:id'), changes)
        if engine.dialect.name == 'postgresql':
            connection.execute(text('ALTER TABLE attractions ALTER COLUMN identity_key SET NOT NULL'))
        connection.execute(text('CREATE UNIQUE INDEX IF NOT EXISTS uq_attractions_identity ON attractions(identity_key)'))
        connection.execute(text('CREATE UNIQUE INDEX IF NOT EXISTS uq_attractions_poi_identity ON attractions(poi_identity_key)'))


def upgrade_knowledge_grounding_schema(engine):
    """Add evidence metadata without deleting documents, attractions or vectors."""
    with engine.begin() as connection:
        tables = set(inspect(connection).get_table_names())
        for table, names in {'knowledge_sources': ('facts', 'provenance'), 'knowledge_chunks': ('facts',)}.items():
            if table not in tables:
                continue
            columns = {c['name'] for c in inspect(connection).get_columns(table)}
            for name in names:
                if name not in columns:
                    connection.execute(text(f"ALTER TABLE {table} ADD COLUMN {name} JSON NOT NULL DEFAULT '{{}}'"))


def upgrade_heatmap_schema(engine):
    """Existing location ingestion uses the map provider's GCJ02 output, unchanged here."""
    with engine.begin() as connection:
        columns = {c['name'] for c in inspect(connection).get_columns('attractions')}
        for name, definition in {
            'category': "VARCHAR(50) NOT NULL DEFAULT '其他'",
            'level': "VARCHAR(10) NOT NULL DEFAULT ''",
            'coordinate_system': "VARCHAR(12) NOT NULL DEFAULT 'GCJ02'",
        }.items():
            if name not in columns:
                connection.execute(text(f'ALTER TABLE attractions ADD COLUMN {name} {definition}'))
        connection.execute(text('CREATE INDEX IF NOT EXISTS ix_attractions_category ON attractions(category)'))
        if engine.dialect.name == 'postgresql':
            # Native geometric point/GiST is available on every PostgreSQL installation;
            # never claim a pair of B-tree indexes is a spatial index or label GCJ02 as EPSG:4326.
            connection.execute(text('CREATE INDEX IF NOT EXISTS ix_attractions_location_gist ON attractions USING gist (point(longitude, latitude)) WHERE longitude BETWEEN -180 AND 180 AND latitude BETWEEN -90 AND 90'))


def upgrade_attraction_profile_schema(engine):
    additions = {'description': 'TEXT', 'opening_hours': 'VARCHAR(300)',
                 'contact_phone': 'VARCHAR(50)', 'cover_image': 'TEXT'}
    with engine.begin() as connection:
        columns = {c['name'] for c in inspect(connection).get_columns('attractions')}
        for name, sql_type in additions.items():
            if name not in columns:
                connection.execute(text(f'ALTER TABLE attractions ADD COLUMN {name} {sql_type}'))


def upgrade_destination_workflow_schema(engine):
    # Unknown historical provenance stays unknown; never auto-approve seed data.
    with engine.begin() as connection:
        for table, column in [('destinations', 'created_by_id'), ('attractions', 'managed_by_id')]:
            columns = {c['name'] for c in inspect(connection).get_columns(table)}
            if column not in columns:
                connection.execute(text(f'ALTER TABLE {table} ADD COLUMN {column} INTEGER REFERENCES users(id)'))
            connection.execute(text(f'CREATE INDEX IF NOT EXISTS ix_{table}_{column} ON {table}({column})'))


def upgrade_identity_schema(engine):
    additions = {'public_id': 'VARCHAR(100)', 'home_province': 'VARCHAR(50)',
                 'home_city': 'VARCHAR(50)', 'avatar': 'TEXT', 'signature': 'VARCHAR(200)'}
    with engine.begin() as connection:
        columns = {c['name'] for c in inspect(connection).get_columns('users')}
        for name, sql_type in additions.items():
            if name not in columns:
                connection.execute(text(f'ALTER TABLE users ADD COLUMN {name} {sql_type}'))
        if engine.dialect.name == 'postgresql':
            avatar_type = next(c['type'] for c in inspect(connection).get_columns('users') if c['name'] == 'avatar')
            if getattr(avatar_type, 'length', None) is not None:
                connection.execute(text('ALTER TABLE users ALTER COLUMN avatar TYPE TEXT'))
        connection.execute(text('CREATE UNIQUE INDEX IF NOT EXISTS ix_users_public_id ON users(public_id)'))


def upgrade_public_content_feed(engine):
    if engine.dialect.name != 'postgresql':
        return
    with engine.begin() as connection:
        connection.execute(text('''
            CREATE OR REPLACE FUNCTION notify_local_content_change() RETURNS trigger
            LANGUAGE plpgsql AS $$ BEGIN
                PERFORM pg_notify('tripkit_local_contents', TG_TABLE_SCHEMA);
                RETURN NULL;
            END $$
        '''))
        connection.execute(text('DROP TRIGGER IF EXISTS local_content_change ON local_contents'))
        connection.execute(text('''CREATE TRIGGER local_content_change
            AFTER INSERT OR UPDATE OR DELETE OR TRUNCATE ON local_contents
            FOR EACH STATEMENT EXECUTE FUNCTION notify_local_content_change()'''))


def upgrade_attraction_stats_feed(engine):
    if engine.dialect.name != 'postgresql':
        return
    with engine.begin() as connection:
        connection.execute(text('''
            CREATE OR REPLACE FUNCTION notify_attraction_stats_change() RETURNS trigger
            LANGUAGE plpgsql AS $$ BEGIN
                PERFORM pg_notify('tripkit_attraction_stats', TG_TABLE_SCHEMA);
                RETURN NULL;
            END $$
        '''))
        for table in ('personal_data', 'tourism_behaviors', 'attractions', 'destinations',
                      'users', 'user_scopes', 'roles', 'permissions', 'user_roles',
                      'role_permissions', 'refresh_tokens'):
            exists = connection.scalar(text('''
                SELECT EXISTS (
                    SELECT 1 FROM pg_trigger
                    WHERE tgname = 'attraction_stats_change'
                      AND tgrelid = to_regclass(:table_name)
                      AND NOT tgisinternal
                )
            '''), {'table_name': table})
            if not exists:
                connection.execute(text(f'''CREATE TRIGGER attraction_stats_change
                    AFTER INSERT OR UPDATE OR DELETE OR TRUNCATE ON {table}
                    FOR EACH STATEMENT EXECUTE FUNCTION notify_attraction_stats_change()'''))


def upgrade_dashboard_schema(engine):
    with engine.begin() as connection:
        columns = {c["name"] for c in inspect(connection).get_columns("guide_documents")}
        if "created_at" not in columns:
            sql_type = "TIMESTAMP WITH TIME ZONE" if engine.dialect.name == "postgresql" else "DATETIME"
            connection.execute(text(f"ALTER TABLE guide_documents ADD COLUMN created_at {sql_type}"))
            # Historical creation dates are unknown. Never substitute last-edit time.


def upgrade_agent_schema(engine):
    additions = {'guide_document_id': 'INTEGER REFERENCES guide_documents(id)', 'region': 'VARCHAR(100)',
                 'requirements': 'JSON', 'request_key': 'VARCHAR(36)', 'outcome': 'VARCHAR(30)', 'error_message': 'TEXT', 'user_change': 'TEXT',
                 'monitor_events': 'BOOLEAN NOT NULL DEFAULT FALSE', 'user_input': 'TEXT',
                 'workflow_options': 'JSON', 'pending_input': 'JSON'}
    with engine.begin() as connection:
        columns = {c['name'] for c in inspect(connection).get_columns('agent_runs')}
        for name, sql_type in additions.items():
            if name not in columns:
                connection.execute(text(f'ALTER TABLE agent_runs ADD COLUMN {name} {sql_type}'))
        connection.execute(text('CREATE UNIQUE INDEX IF NOT EXISTS uq_agent_run_request ON agent_runs(user_id, request_key)'))
        connection.execute(text('CREATE INDEX IF NOT EXISTS ix_agent_runs_region ON agent_runs(region)'))
        if 'agent_execution_logs' in inspect(connection).get_table_names():
            log_columns = {c['name'] for c in inspect(connection).get_columns('agent_execution_logs')}
            for name, definition in {'attempts': 'INTEGER NOT NULL DEFAULT 1',
                                     'model_calls': 'INTEGER NOT NULL DEFAULT 0'}.items():
                if name not in log_columns:
                    connection.execute(text(f'ALTER TABLE agent_execution_logs ADD COLUMN {name} {definition}'))
