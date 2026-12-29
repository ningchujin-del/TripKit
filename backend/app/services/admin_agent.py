"""Owner-scoped command history and background execution, separate from trip memory."""
import asyncio
from datetime import UTC, datetime
from hashlib import sha256
import json
import logging
from uuid import uuid4
from fastapi import HTTPException
from sqlalchemy import select, func
from app.agents.agents.admin_management_agent import AdminManagementAgent, summarize
from app.agents.llm.manager import LLMManager
from app.agents.tools.admin_management import AdminManagementTools, available_tools, tool_catalog
from app.models.admin_agent import AdminAgentConversation, AdminAgentRun
from app.models.user import User
from app.rbac import permissions, region_for

logger = logging.getLogger(__name__)


def access_signature(db,user):
    return sha256(json.dumps([region_for(db,user),sorted(user.role_codes),sorted(permissions(user))]).encode()).hexdigest()


def authorized(db,user,ident):
    row = db.get(AdminAgentConversation,str(ident))
    if not row:
        raise HTTPException(404,'管理会话不存在')
    if row.user_id != user.id:
        raise HTTPException(403,'只能访问自己的管理会话')
    if row.access_signature != access_signature(db,user):
        raise HTTPException(409,'账号权限或管辖城市已变化，请开始新的管理对话')
    return row


def run_json(run):
    return dict(id=run.id,conversation_id=run.conversation_id,instruction=run.instruction,
                status=run.status,phase=run.phase,steps=run.steps,response=run.response,error=run.error,
                started_at=run.started_at,finished_at=run.finished_at)


def start_command(db,user,data,*,config):
    if not available_tools(user):
        raise HTTPException(403,'当前账号没有可用的管理工具')
    # No model or external request occurs while the account lock is held.
    db.scalar(select(User.id).where(User.id==user.id).with_for_update())
    existing = db.get(AdminAgentRun,str(data.request_id))
    if existing:
        if existing.user_id != user.id:
            raise HTTPException(403,'不能访问其他账号的指令')
        authorized(db,user,existing.conversation_id)
        if (existing.instruction != data.instruction or existing.context != data.context
                or data.conversation_id and str(data.conversation_id)!=existing.conversation_id):
            raise HTTPException(409,'相同请求编号不能用于不同管理指令')
        return existing,False
    if db.scalar(select(AdminAgentRun.id).where(AdminAgentRun.user_id==user.id,AdminAgentRun.status=='running').limit(1)):
        raise HTTPException(409,'已有管理指令正在执行，请先等待当前指令完成')
    # Check capacity after idempotency: retrying an admitted command must still
    # return its receipt when every worker slot is occupied.
    active = db.scalar(select(func.count()).select_from(AdminAgentRun).where(AdminAgentRun.status=='running'))
    if active >= config.agent_max_concurrency:
        raise HTTPException(429,'当前管理指令较多，请稍后再试')
    thread = authorized(db,user,data.conversation_id) if data.conversation_id else AdminAgentConversation(
        id=str(uuid4()),user_id=user.id,access_signature=access_signature(db,user),title=data.instruction[:100])
    db.add(thread);db.flush()
    run = AdminAgentRun(id=str(data.request_id),conversation_id=thread.id,user_id=user.id,
                        instruction=data.instruction,context=data.context,status='running')
    db.add(run);thread.updated_at=datetime.now(UTC)
    from app.rbac import audit
    audit(db,user,'admin_agent_command',f'run:{run.id}')
    db.commit()
    return run,True


class AdminAgentManager:
    def __init__(self):
        self.tasks = {}

    def start(self,factory,run_id,config,*,llm=None):
        if run_id in self.tasks:
            return
        task = asyncio.create_task(self.execute(factory,run_id,config,llm=llm))
        self.tasks[run_id] = task
        task.add_done_callback(lambda done:self.tasks.pop(run_id,None) if self.tasks.get(run_id) is done else None)

    async def execute(self,factory,run_id,config,*,llm=None):
        async def progress(kind,value):
            with factory() as db:
                run = db.get(AdminAgentRun,run_id)
                if not run or run.status != 'running':
                    raise asyncio.CancelledError()
                user = db.get(User,run.user_id)
                if not user or user.status!='active':
                    raise HTTPException(403,'账号已停用')
                authorized(db,user,run.conversation_id)
                if kind=='step':
                    steps = [dict(s) for s in run.steps or []]
                    steps = [s for s in steps if s['id']!=value['id']]+[value]
                    run.steps = sorted(steps,key=lambda s:s['id'])
                    run.phase = value['summary'][:200]
                else:
                    run.phase = value['message'][:200]
                db.commit()
        try:
            with factory() as db:
                run = db.get(AdminAgentRun,run_id)
                if not run or run.status!='running':
                    return
                user = db.get(User,run.user_id)
                if not user or user.status!='active':
                    raise HTTPException(403,'账号已停用')
                authorized(db,user,run.conversation_id)
                catalog = tool_catalog(user)
                history = list(db.scalars(select(AdminAgentRun).where(
                    AdminAgentRun.user_id==run.user_id, AdminAgentRun.conversation_id==run.conversation_id,
                    AdminAgentRun.id!=run.id,
                    AdminAgentRun.status!='running').order_by(AdminAgentRun.started_at.desc()).limit(4)))
                memory = [dict(instruction=r.instruction,response={
                    'reply':(r.response or {}).get('reply','')[:1500],
                    'results':[{k:v for k,v in step.items() if k in ('name','status','summary','items','collection_id')}
                               for step in (r.response or {}).get('results',[])[:4]],
                }) for r in reversed(history)]
                owner_id,instruction,context = run.user_id,run.instruction,dict(run.context or {})
            tools = AdminManagementTools(factory,owner_id,config,run_id,instruction)
            agent = AdminManagementAgent(llm or LLMManager(config),tools,catalog,progress)
            async with asyncio.timeout(min(180,config.agent_timeout_seconds)):
                result = await agent.invoke(instruction,context,memory)
            with factory() as db:
                run = db.get(AdminAgentRun,run_id)
                if run and run.status=='running':
                    run.response = result['response']
                    run.status = 'needs_input' if result['response']['needs_clarification'] else 'succeeded'
                    outcomes = result['response']['results']
                    if run.status!='needs_input' and any(r['status']=='failed' for r in outcomes):
                        run.status = 'failed' if all(r['status']=='failed' for r in outcomes) else 'partial'
                    run.phase = {'needs_input':'需要补充信息','succeeded':'指令已完成','partial':'部分操作已完成','failed':'指令未完成'}[run.status]
                    run.finished_at = datetime.now(UTC)
                    db.commit()
        except BaseException as error:
            message = (str(error.detail) if isinstance(error,HTTPException) else
                       '指令处理超时，请检查已完成步骤后继续。' if isinstance(error,TimeoutError) else
                       '服务重启或指令已停止，请检查已完成步骤；不会自动重放写入操作。' if isinstance(error,asyncio.CancelledError) else
                       '指令暂未处理完成，请检查模型或工具服务后重试。')
            with factory() as db:
                run = db.get(AdminAgentRun,run_id)
                if run and run.status=='running':
                    run.status,run.error,run.phase = 'failed',message,'指令未完成'
                    steps = [dict(s) for s in run.steps or []]
                    for step in steps:
                        if step['status']=='running':
                            step.update(status='failed',summary='此步骤结果未确认，请先查询资料状态，避免重复写入。')
                    run.steps = steps
                    run.response = summarize(steps)
                    run.finished_at = datetime.now(UTC)
                    db.commit()
            logger.warning('Admin command stopped: error_type=%s',type(error).__name__)

    def recover(self,factory):
        with factory() as db:
            for run in db.scalars(select(AdminAgentRun).where(AdminAgentRun.status=='running')):
                run.status,run.phase,run.error = 'failed','服务重启中断','服务重启中断指令，请核对已完成步骤后继续；未自动重放写入。'
                steps = [dict(step) for step in run.steps or []]
                for step in steps:
                    if step['status']=='running':
                        step.update(status='failed',summary='服务重启中断此步骤，请先查询数据状态。')
                run.steps,run.response,run.finished_at = steps,summarize(steps),datetime.now(UTC)
            db.commit()

    async def shutdown(self):
        tasks = list(self.tasks.values())
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks,return_exceptions=True)


manager = AdminAgentManager()
