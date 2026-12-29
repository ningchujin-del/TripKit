from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker
from app.api.v1.agents import get_provider
from app.db.session import get_db
from app.rbac import current_user
from app.agents.schemas.admin_operations import AdminCommandRequest
from app.agents.tools.admin_management import available_tools, tool_catalog
from app.agents.llm.manager import LLMManager
from app.models.admin_agent import AdminAgentConversation, AdminAgentRun
from app.services.admin_agent import access_signature, authorized, manager, run_json, start_command

router = APIRouter(prefix='/api/admin/assistant', tags=['admin assistant'])


@router.get('/capabilities')
def capabilities(user=Depends(current_user)):
    actions = tool_catalog(user)
    if not actions:
        raise HTTPException(403, '当前账号没有管理工具权限')
    return dict(actions=actions, mode='agent')


def get_agent_llm(provider=Depends(get_provider)):
    try:
        provider.ensure_configured()
    except Exception:
        raise HTTPException(503,'管理智能体的模型服务尚未配置') from None
    return LLMManager(provider.config)


@router.post('/commands', status_code=202)
async def command(data: AdminCommandRequest, user=Depends(current_user), db:Session=Depends(get_db),
                  llm=Depends(get_agent_llm)):
    run,fresh = start_command(db,user,data,config=llm.config)
    response = run_json(run)
    factory = sessionmaker(bind=db.get_bind(),expire_on_commit=False)
    db.rollback()
    if fresh:
        manager.start(factory,response['id'],llm.config,llm=llm)
    return response


@router.get('/conversations')
def conversations(user=Depends(current_user),db:Session=Depends(get_db)):
    if not available_tools(user):
        raise HTTPException(403,'当前账号没有管理工具权限')
    rows = db.scalars(select(AdminAgentConversation).where(AdminAgentConversation.user_id==user.id,
        AdminAgentConversation.access_signature==access_signature(db,user))
        .order_by(AdminAgentConversation.updated_at.desc()).limit(20))
    return [dict(id=row.id,title=row.title,updated_at=row.updated_at) for row in rows]


@router.get('/conversations/{conversation_id}')
def conversation(conversation_id:str,user=Depends(current_user),db:Session=Depends(get_db)):
    row = authorized(db,user,conversation_id)
    turns = list(db.scalars(select(AdminAgentRun).where(AdminAgentRun.conversation_id==row.id)
        .order_by(AdminAgentRun.started_at.desc()).limit(30)))
    return dict(id=row.id,title=row.title,runs=[run_json(run) for run in reversed(turns)])


@router.get('/commands/{request_id}')
def command_status(request_id:str,user=Depends(current_user),db:Session=Depends(get_db)):
    run = db.get(AdminAgentRun,request_id)
    if not run:
        raise HTTPException(404,'管理指令不存在')
    authorized(db,user,run.conversation_id)
    return run_json(run)
