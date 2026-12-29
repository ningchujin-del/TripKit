"""Public content snapshots shared by all SSE subscribers in one worker.

PostgreSQL NOTIFY is delivered only after commit and reaches every worker.
The periodic reconciliation also covers city visibility and reconnect gaps.
"""
import asyncio
import hashlib
import json
import logging
from contextlib import suppress

from sqlalchemy import or_, select

from app.models.access import LocalContent
from app.rbac import as_utc
from app.services.destination_catalog import ready_cities

logger = logging.getLogger(__name__)
CHANNEL = 'tripkit_local_contents'


def public_contents(db, query=''):
    # Announcements do not depend on whether scenic spots have been created.
    statement = select(LocalContent).where(
        LocalContent.published.is_(True),
        or_(LocalContent.kind == 'announcement', LocalContent.region.in_(ready_cities(db))))
    if query.strip():
        statement = statement.where(or_(LocalContent.region.contains(query.strip(), autoescape=True),
                                       LocalContent.title.contains(query.strip(), autoescape=True)))
    return [dict(id=row.id, region=row.region, kind=row.kind, title=row.title, body=row.body,
                 updated_at=as_utc(row.updated_at).isoformat())
            for row in db.scalars(statement.order_by(LocalContent.updated_at.desc(), LocalContent.id.desc()).limit(200))]


class PublicContentFeed:
    channel = CHANNEL
    table = 'local_contents'
    def __init__(self, session_factory):
        self.session_factory = session_factory
        self.snapshot = '[]'
        self.revision = ''
        self.subscribers = set()
        self.task = None

    async def refresh(self):
        def read():
            # Never pin a pooled database connection for an SSE client.
            with self.session_factory() as db:
                return json.dumps(public_contents(db), ensure_ascii=False, separators=(',', ':'))
        snapshot = await asyncio.to_thread(read)
        revision = hashlib.sha256(snapshot.encode()).hexdigest()
        if revision != self.revision:
            self.snapshot, self.revision = snapshot, revision
            for queue in tuple(self.subscribers):
                if not queue.full():
                    queue.put_nowait(True)

    async def start(self):
        await self.refresh()
        self.task = asyncio.create_task(self._watch(), name='public-content-feed')

    async def stop(self):
        if self.task:
            self.task.cancel()
            with suppress(asyncio.CancelledError):
                await self.task
            self.task = None

    async def _watch(self):
        while True:
            try:
                with self.session_factory() as db:
                    bind = db.get_bind()
                if bind.dialect.name != 'postgresql':
                    await asyncio.sleep(1)
                    await self.refresh()
                    continue
                import psycopg
                args, options = bind.dialect.create_connect_args(bind.url)
                options = dict(options, autocommit=True, connect_timeout=5)
                def connect():
                    connection = psycopg.Connection.connect(*args, **options)
                    try:
                        from psycopg import sql
                        connection.execute(sql.SQL('LISTEN {}').format(sql.Identifier(self.channel)))
                        schema = connection.execute("""SELECT n.nspname FROM pg_class c
                            JOIN pg_namespace n ON n.oid=c.relnamespace
                            WHERE c.oid=to_regclass(%s)""", (self.table,)).fetchone()[0]
                        return connection, schema
                    except BaseException:
                        connection.close()
                        raise
                # A sync listener in a worker thread also supports Windows'
                # Proactor loop; psycopg async connections cannot run on it.
                connection, schema = await asyncio.to_thread(connect)
                try:
                    await self.refresh()  # Catch commits between initial read and LISTEN.
                    reconciled = asyncio.get_running_loop().time()
                    def notified():
                        return any(n.payload == schema for n in connection.notifies(timeout=1, stop_after=1))
                    while True:
                        changed = await asyncio.to_thread(notified)
                        if changed or asyncio.get_running_loop().time() - reconciled >= 15:
                            await self.refresh()
                            reconciled = asyncio.get_running_loop().time()
                finally:
                    connection.close()
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.warning('Database feed connection interrupted (%s); reconnecting', type(exc).__name__)
                with suppress(Exception):
                    await self.refresh()
                await asyncio.sleep(2)
