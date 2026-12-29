from app.core.agent_policy import execution_policy, route_policy
from app.agents.services.observations import record_tool
from app.agents.provider import AgentError
from app.services.scenic_grounding import grounded_catalog
import asyncio


async def retrieve_knowledge(state, runtime):
    """检索数据库中的同城景点证据。"""
    if runtime.retrieve_knowledge is None:
        raise AgentError('pgvector 检索服务未装配，未调用规划智能体')
    attempt = 0
    limits = execution_policy.get()
    for attempt in range(limits.knowledge_attempts):
        result = await runtime.retrieve_knowledge({**state, 'retrieval_attempt': attempt})
        record_tool('knowledge.retrieve', result.get('status'), source=result.get('storage'),
                    references=[hit.get('citation') for hit in result.get('sources', []) if hit.get('citation')])
        if result.get('status') == 'ready' and result.get('sources'):
            break
        if (result.get('storage') != 'pgvector' or result.get('status') != 'empty'
                or attempt+1 >= limits.knowledge_attempts or not state.get('catalog')):
            break
        await runtime.emit('knowledge_retry', {'attempt': attempt+1,
            'message': '景点证据不足，按目的地和用户条件补充一次检索。'})
    return {'knowledge_probe': result, 'retrieval_attempt': attempt}


def needs_supplement(state, policy):
    result = state['knowledge_probe']
    req = state['requirements']
    requested = (state.get('itinerary_change') or {}).get('add_attraction_names') or []
    local = result.get('sources') and result.get('storage') == 'pgvector'
    try:
        candidates = grounded_catalog(state.get('catalog', []), result, req['destination']) if local else []
    except AgentError:
        candidates = []
    areas = {row.get('area') or row.get('district') or row.get('adcode') for row in candidates}
    areas.discard(None)
    areas.discard('')
    return bool(requested or len(candidates) < max(4, req['days']*policy.min_main_stops)
                or len(areas) < min(2, req['days']))


async def finish_knowledge(state, runtime, *, supplement=False):
    result = state['knowledge_probe']
    attempt = state['retrieval_attempt']
    catalog = state.get('catalog', [])
    if supplement and getattr(runtime, 'supplement_knowledge', None):
        from app.agents.services.model_adapter import deadline_remaining
        remaining = deadline_remaining()
        timeout = execution_policy.get().knowledge_supplement_timeout
        supplement_budget = timeout if remaining is None else min(timeout, remaining-3.0)
        if supplement_budget <= 0:
            await runtime.emit('tool_status', {'service':'scenic_search','label':'目的地景点检索',
                'status':'skipped','notice':'已预留后续行程与成稿时间，跳过非关键实时补采。'})
        else:
            try:
                async with asyncio.timeout(supplement_budget):
                    supplemented = await runtime.supplement_knowledge(state, result)
                catalog, result = supplemented['catalog'], supplemented['knowledge']
                record_tool('knowledge.supplement', result.get('status'), source=result.get('storage'),
                    references=[hit['citation'] for hit in result.get('sources', []) if hit.get('citation')])
            except (TimeoutError, ConnectionError):
                record_tool('knowledge.supplement', 'unavailable', code='timeout_or_connection')
                await runtime.emit('tool_status', {'service':'scenic_search','label':'目的地景点检索',
                    'status':'unavailable','notice':'补充检索超时，保留已取得证据，不生成外部景点。'})
    if result.get('status') != 'ready' or result.get('storage') not in ('pgvector', 'mixed', 'live_tools'):
        raise AgentError(result.get('tool_report', {}).get('notice') or result.get('notice')
                         or '未取得可引用的本地或实时景点证据，未生成攻略', code='evidence_invalid')
    city = state['requirements']['destination']
    # 局部调整应保留用户要求保留日期的证据。
    # 复用的结果仍要通过当前目录指纹检查，并在保存攻略的事务中核对来源和版本。
    change = state.get('itinerary_change') or {}
    if change.get('replan_days') or change.get('add_attraction_names'):
        combined = {row.get('citation'): row for row in
            [*state.get('knowledge', {}).get('sources', []), *result.get('sources', [])]
            if row.get('citation')}
        result = {**result, 'sources': list(combined.values())}
    candidates = grounded_catalog(catalog, result, city)
    valid_citations = {citation for row in candidates for citation in row.get('citation_ids', [])}
    if change.get('replan_days') or change.get('add_attraction_names'):
        result['sources'] = [row for row in result['sources'] if row.get('citation') in valid_citations]
    await runtime.emit('knowledge_retrieval', {key:value for key,value in result.items() if key!='sources'} | {'count':len(result['sources'])})
    return {'knowledge':result,'catalog':candidates,'retrieval_attempt':attempt,'pipeline_trace':[{'stage':'task_decomposition','status':'completed'},
        {'stage':'evidence_retrieval','storage':result['storage'],'status':'completed','evidence_count':len(result['sources'])}]}


async def knowledge(state, runtime):
    """供旧图恢复路径使用，保留原检索节点的交付契约。"""
    state = {**state, **await retrieve_knowledge(state, runtime)}
    return await finish_knowledge(state, runtime, supplement=needs_supplement(state, route_policy.get()))
