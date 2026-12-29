"""清理所有者的生成过程，保留已生成的攻略和长期偏好。"""
from datetime import UTC, datetime
import logging

from fastapi import HTTPException
from sqlalchemy import bindparam, delete, inspect, select, text, update
from sqlalchemy.exc import OperationalError

from app.agents.memory.checkpointer import checkpoint_thread_id, get_checkpointer
from app.models.agent_memory import TravelSpecialistMemory
from app.models.agent_run import AgentExecutionLog, AgentRun, AgentRunEvent
from app.models.audit_log import AuditLog
from app.models.deletion import DeletionRequest
from app.models.user import User

logger = logging.getLogger(__name__)


async def delete_checkpoints(db, user_id, conversation):
    thread = checkpoint_thread_id(user_id, conversation)
    # 分隔符避免误删名称相近的其他会话；LIKE 通配符必须按字面匹配。
    prefix = thread.replace('!', '!!').replace('%', '!%').replace('_', '!_') + ':%'
    condition = "thread_id = :thread OR thread_id LIKE :prefix ESCAPE '!'"
    params = {'thread': thread, 'prefix': prefix}
    if db.get_bind().dialect.name == 'postgresql':
        # 与运行记录共用事务，不能用 saver 的独立自动提交连接。
        connection = db.connection()
        inspector = inspect(connection)
        tables = [table for table in ('checkpoint_writes', 'checkpoint_blobs', 'checkpoints')
                  if inspector.has_table(table)]
        if not tables:
            return
        # 主记录已清理时，写入记录和状态块仍可能留下独立线程。
        query = ' UNION '.join(f'SELECT thread_id FROM {table} WHERE {condition}' for table in tables)
        threads = list(db.scalars(text(query), params))
        for table in tables:
            if threads:
                statement = text(f'DELETE FROM {table} WHERE thread_id IN :threads').bindparams(
                    bindparam('threads', expanding=True))
                db.execute(statement, {'threads': threads})
        remaining = sum(db.scalar(text(f'SELECT count(*) FROM {table} WHERE {condition}'), params)
                        for table in tables)
    else:
        # SQLite 的共享 sidecar 只按线程清理，不能删除整个文件。
        saver = await get_checkpointer(db.get_bind().url.render_as_string(hide_password=False))
        if hasattr(saver, 'conn'):
            async with saver.lock:
                async with saver.conn.execute(
                        'SELECT thread_id FROM checkpoints WHERE ' + condition +
                        ' UNION SELECT thread_id FROM writes WHERE ' + condition, params) as cursor:
                    threads = [row[0] for row in await cursor.fetchall()]
                try:
                    for table in ('writes', 'checkpoints'):
                        await saver.conn.executemany(f'DELETE FROM {table} WHERE thread_id = ?',
                                                     [(value,) for value in threads])
                    async with saver.conn.execute(
                            'SELECT (SELECT count(*) FROM checkpoints WHERE ' + condition +
                            ') + (SELECT count(*) FROM writes WHERE ' + condition + ')', params) as cursor:
                        remaining = (await cursor.fetchone())[0]
                    await saver.conn.commit()
                except BaseException:
                    await saver.conn.rollback()
                    raise
        else:
            def belongs(value):
                return value == thread or value.startswith(thread + ':')
            threads = {item.config['configurable']['thread_id'] async for item in saver.alist(None)
                       if belongs(item.config['configurable']['thread_id'])}
            for value in threads:
                await saver.adelete_thread(value)
            remaining = len([item async for item in saver.alist(None)
                             if belongs(item.config['configurable']['thread_id'])])
    if remaining:
        logger.warning('生成历史删除后仍有 checkpoint 残留：user_id=%s，conversation=%s，count=%s',
                       user_id, conversation, remaining)


async def delete_history(db, run_id: int, user_id: int, active_tasks):
    try:
        # 与新建、续跑请求共用用户锁，避免删除时创建新的会话线程。
        db.scalar(select(User.id).where(User.id == user_id).with_for_update(nowait=True))
        selected = db.get(AgentRun, run_id)
        if selected is None:
            raise HTTPException(404, '生成记录不存在或已删除')
        if selected.user_id != user_id:
            raise HTTPException(403, '只能删除自己的生成记录')
        query = select(AgentRun).where(AgentRun.user_id == user_id)
        query = query.where(AgentRun.thread_id == selected.thread_id) if selected.thread_id else query.where(AgentRun.id == run_id)
        runs = list(db.scalars(query.with_for_update(nowait=True)))
        if any(run.status in {'pending', 'running', 'queued', 'cancelling'} or
               (run.id in active_tasks and not active_tasks[run.id].done()) for run in runs):
            raise HTTPException(409, '这次旅行仍在生成，请先停止生成，待任务停止后再删除')
        run_ids = [run.id for run in runs]
        conversation = selected.thread_id or str(selected.id)
        thread_id = selected.thread_id
        db.execute(delete(AgentRunEvent).where(AgentRunEvent.run_id.in_(run_ids)))
        db.execute(delete(AgentExecutionLog).where(AgentExecutionLog.run_id.in_(run_ids)))
        db.execute(delete(TravelSpecialistMemory).where(TravelSpecialistMemory.run_id.in_(run_ids)))
        # 攻略仍存在，其删除审批快照继续有效。
        db.execute(update(DeletionRequest).where(
            DeletionRequest.resource_type == 'runs', DeletionRequest.resource_id.in_(run_ids),
        ).values(snapshot={}, fingerprint='', pending_key=None, status='invalidated',
                  review_note='原旅行会话已由所有者删除', reviewed_at=datetime.now(UTC)))
        db.execute(delete(AgentRun).where(AgentRun.id.in_(run_ids)))
        await delete_checkpoints(db, user_id, conversation)
        db.add(AuditLog(operator_id=user_id, action='agent_history_delete', resource=f'run:{run_id};count:{len(runs)}'))
        result = dict(deleted=True, thread_id=thread_id, run_ids=run_ids,
                      message='已删除本次生成的过程记录与中间数据，已生成的攻略已保留')
        db.commit()
        return result
    except OperationalError as error:
        db.rollback()
        if getattr(error.orig, 'sqlstate', None) == '55P03':
            raise HTTPException(409, '这次旅行正在处理其他操作，请稍后重试删除') from None
        raise
    except BaseException:
        db.rollback()
        raise
