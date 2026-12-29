from fastapi import APIRouter, Depends, HTTPException
from app.agents.tools.mcp_gateway import MCPGateway, SERVICES, report
from app.core.config import settings
from app.rbac import require

router = APIRouter(prefix='/api', tags=['MCP services'])


@router.get('/agent-tools/services')
def services(user=Depends(require('plan.generate'))):
    rows = [report(settings, name) for name in SERVICES]
    return rows


@router.post('/admin/mcp-services/{service}/probe')
async def probe(service: str, user=Depends(require('config.manage'))):
    if service not in SERVICES:
        raise HTTPException(404, '服务不存在')
    return await MCPGateway(settings).probe(service)
