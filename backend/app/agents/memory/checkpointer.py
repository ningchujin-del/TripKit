"""为 PostgreSQL 和本地 SQLite 创建持久化 LangGraph 检查点存储。"""
import asyncio
from pathlib import Path
from sqlalchemy.engine import make_url

_async_guard = asyncio.Lock()
_savers = {}
_connections = {}


def checkpoint_thread_id(user_id: int, conversation_id: str, run_id: int | None = None) -> str:
    """用已验证的所有者标识隔离调用方传入的会话编号。"""
    run_suffix = f':run:{int(run_id)}' if run_id is not None else ''
    return f'user:{int(user_id)}:conversation:{conversation_id}{run_suffix}'


async def get_checkpointer(database_url: str):
    """为本进程中每个已配置的数据库创建一个检查点存储实例。

    PostgreSQL 将检查点与应用数据存放在同一数据库。本地 SQLite 使用独立文件。内存 SQLite 测试库没有持久化路径，使用 InMemorySaver。
    """
    loop_key = (database_url, id(asyncio.get_running_loop()))
    async with _async_guard:
        if loop_key in _savers:
            return _savers[loop_key]
        url = make_url(database_url)
        if url.get_backend_name() == 'sqlite':
            database = url.database
            if not database or database == ':memory:':
                from langgraph.checkpoint.memory import InMemorySaver
                saver = InMemorySaver()
            else:
                import aiosqlite
                from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver
                checkpoint_path = Path(database).resolve().with_name(Path(database).stem + '_langgraph_checkpoints.sqlite3')
                checkpoint_path.parent.mkdir(parents=True, exist_ok=True)
                connection = await aiosqlite.connect(str(checkpoint_path))
                saver = AsyncSqliteSaver(connection)
                await saver.setup()
                _connections[loop_key] = connection
        elif url.get_backend_name() == 'postgresql':
            import psycopg
            from psycopg.rows import dict_row
            from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
            dsn = database_url.replace('postgresql+psycopg://', 'postgresql://', 1)
            connection = await psycopg.AsyncConnection.connect(dsn, autocommit=True, prepare_threshold=0,
                                                               row_factory=dict_row)
            saver = AsyncPostgresSaver(connection)
            await saver.setup()
            _connections[loop_key] = connection
        else:
            raise ValueError(f'Unsupported checkpointer database: {url.get_backend_name()}')
        _savers[loop_key] = saver
        return saver


async def close_checkpointers() -> None:
    """应用正常关闭时释放共享检查点存储连接。"""
    async with _async_guard:
        for connection in _connections.values():
            await connection.close()
        _connections.clear()
        _savers.clear()
