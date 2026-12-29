"""Persistent runs and replayable progress; a disconnected browser does not cancel work."""
import asyncio
import logging
from time import monotonic, perf_counter
import httpx
from fastapi import HTTPException
from datetime import UTC, datetime
from sqlalchemy import select
from sqlalchemy.orm import sessionmaker
from app.agents.services.model_adapter import StructuredModelAdapter, current_deadline, record_elapsed
from app.agents.services.workflow import TravelAgentSystem, summarize_execution
from app.agents.provider import AgentError, ModelProvider
from app.agents.runtime import GraphRuntime
from app.agents.tools.mcp_gateway import MCPGateway
from app.agents.tools.mcp_weather import MCPWeatherTool
from app.agents.memory.conversation_memory import load_memory
from app.agents.memory.travel_specialists import load_specialists, save_specialists
from app.agents.memory.checkpointer import get_checkpointer, checkpoint_thread_id
from app.agents.tools.travel_event_tools import TravelEventTools
from app.models.access import GuideDocument
from app.models.agent_run import AgentRun, AgentExecutionLog, AgentRunEvent
from app.models.audit_log import AuditLog
from app.models.user import User
from app.services.runtime_config import runtime_config
from app.services.destination_catalog import catalog_snapshot, validate_guide_catalog, require_ready_city
from app.services.geography import domestic_city
from app.rbac import permissions

TERMINAL = {'succeeded', 'failed', 'cancelled'}
WAITING = {'awaiting_input', 'awaiting_approval'}
ACTIVE = ('pending', 'running')
logger = logging.getLogger(__name__)


def locked_run(db, run_id):
    return db.scalar(select(AgentRun).where(AgentRun.id == run_id).with_for_update()
                     .execution_options(populate_existing=True))


def append_event(db, run_id, event, payload):
    row = AgentRunEvent(run_id=run_id, event=event, payload=payload)
    db.add(row)
    return row


def latest_run_event(db, run_id, event):
    return db.scalar(select(AgentRunEvent).where(AgentRunEvent.run_id == run_id,
        AgentRunEvent.event == event).order_by(AgentRunEvent.id.desc()).limit(1))


class RunManager:
    """One server process owns its tasks. State/events survive process restarts."""
    def __init__(self):
        self.tasks = {}

    def start(self, factory, run_id, model=None, weather=None, *, resume=False, resume_value=None):
        existing = self.tasks.get(run_id)
        if existing and not existing.done():
            return existing
        task = asyncio.create_task(self.execute(factory, run_id, model, weather, resume=resume, resume_value=resume_value))
        self.tasks[run_id] = task
        task.add_done_callback(lambda finished: self.tasks.pop(run_id, None)
                              if self.tasks.get(run_id) is finished else None)
        return task

    def cancel(self, run_id):
        task = self.tasks.get(run_id)
        if task:
            task.cancel()

    async def shutdown(self):
        tasks = list(self.tasks.values())
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)

    async def execute(self, factory, run_id, model=None, weather=None, *, resume=False, resume_value=None):
        logs = {}
        gateway = None
        provider_client = None
        began_at = monotonic()
        began_wall = datetime.now(UTC)
        timing = {'db_ms': 0, 'queue_ms': 0}
        deadline_token = current_deadline.set(None)
        execution_id = None

        def owns_execution(db, run):
            if not run or run.status != 'running':
                return False
            started = latest_run_event(db, run_id, 'started')
            return started is not None and started.id == execution_id

        def persist_progress(event, payload):
            started = perf_counter()
            with factory() as db:
                run = locked_run(db, run_id)
                if not owns_execution(db, run):
                    raise asyncio.CancelledError()
                account = db.get(User, run.user_id)
                if not account or account.status != 'active' or 'plan.generate' not in permissions(account):
                    raise AgentError('账号权限已变化，本次生成已停止')
                append_event(db, run_id, event, payload)
                node, revision = payload.get('node'), payload.get('revision', 0)
                if event == 'node_start':
                    log = AgentExecutionLog(run_id=run_id, node_name=node, status='running',
                        input_summary=f'revision:{revision}', created_at=datetime.now(UTC))
                    db.add(log)
                    db.flush()
                    logs[(node, revision)] = log.id
                elif event == 'node_end':
                    log = db.get(AgentExecutionLog, logs.get((node, revision))) if (node, revision) in logs else None
                    if log:
                        log.status, log.duration_ms = payload['status'], payload['duration_ms']
                        log.attempts, log.model_calls = payload.get('attempts', 1), payload.get('model_calls', 0)
                        log.output_summary = payload.get('message', '节点完成')
                db.commit()
            record_elapsed('db_ms', started, timing)

        async def emit(event, payload):
            started = perf_counter()
            if factory.kw['bind'].dialect.name == 'postgresql':
                # The session belongs to the worker thread for the entire transaction.
                await asyncio.to_thread(persist_progress, event, payload)
            else:
                persist_progress(event, payload)
            record_elapsed('progress_ms', started)

        try:
            db_started = perf_counter()
            with factory() as db:
                run = locked_run(db, run_id)
                if not run or run.status != 'pending':
                    return
                account = db.get(User, run.user_id)
                if not account or account.status != 'active' or 'plan.generate' not in permissions(account):
                    raise AgentError('账号权限已变化，本次生成已停止')
                run.status = 'running'
                requirements = dict(run.requirements or {})
                memory_context = load_memory(db, run.user_id, run.thread_id or '', run.region)
                specialist_memory = {} if resume else load_specialists(db, run.user_id, run.thread_id, run.region)
                configured, policy = runtime_config(db)
                catalog = catalog_snapshot(db, run.region) if run.region else []
                queued_event = latest_run_event(db, run_id, 'queued')
                queued = queued_event.created_at if queued_event else None
                if queued is not None:
                    queued = queued.replace(tzinfo=UTC) if queued.tzinfo is None else queued
                    timing['queue_ms'] = max(0, round((began_wall-queued).total_seconds()*1000))
                started_event = append_event(db, run_id, 'started',
                    {'run_id': run_id, 'status': 'running', 'queue_ms': timing['queue_ms']})
                db.flush()
                execution_id = started_event.id
                db.commit()
            record_elapsed('db_ms', db_started, timing)
            if model is None or (type(model) is ModelProvider and model.client is None):
                provider_client = httpx.AsyncClient(timeout=configured.agent_node_timeout_seconds)
                provider = ModelProvider(config=configured if model is None else model.config, client=provider_client)
            else:
                provider = model
            structured_model = StructuredModelAdapter.wrap(provider)
            gateway = MCPGateway(configured, structured_model, emit, reuse_http=True)
            forecast = weather or MCPWeatherTool(gateway, enabled=policy.weather_enabled)
            from app.services.knowledge_service import retrieve
            from app.services.embeddings import EmbeddingProvider
            from app.services.scenic_grounding import current_scenic_memory
            async def retrieve_scenic_evidence(state):
                req=state['requirements']
                if not state.get('catalog'):
                    return {'status':'empty', 'storage':'pgvector', 'sources':[],
                            'notice':'本市暂无本地景点资料，正在从真实工具检索景点'}
                task=state.get('task',{})
                question=' '.join([req['destination'],str(req['days'])+'天旅行',task.get('goal',''),
                    *task.get('priorities',[]),*req.get('interests',[]),req.get('notes',''),
                    (state.get('itinerary_change') or {}).get('instruction', '')])
                if state.get('retrieval_attempt'):
                    question = req['destination']+' 景点 开放时间 门票 '+question
                embeddings = EmbeddingProvider(configured)
                result = await retrieve(factory,req['destination'],question,provider=embeddings,
                    top_k=min(30, max(configured.rag_top_k, req['days']*4+14)),
                    attraction_ids=[row['attraction_id'] for row in state.get('catalog', []) if type(row.get('attraction_id')) is int],require_attractions=True)
                remembered = state.get('scenic_memory_sources', [])
                if remembered and result.get('status') == 'ready' and result.get('storage') == 'pgvector':
                    with factory() as db:
                        verified = current_scenic_memory(db, req['destination'], embeddings.profile, remembered)
                    current = {row.get('attraction_id') for row in result.get('sources', [])}
                    result['sources'] = [*result.get('sources', []), *(row for row in verified if row['attraction_id'] not in current)][:30]
                return result
            async def supplement_scenic_evidence(state, result):
                from app.agents.tools.scenic_discovery import ScenicDiscoveryTool
                from app.services.tool_scenic_evidence import persist_places, catalog_from_evidence
                from app.services.scenic_grounding import grounded_catalog
                req = state['requirements']
                # Verify availability again at lookup time; provider output never opens a city.
                with factory() as db:
                    require_ready_city(db, req['destination'])
                    current_catalog = catalog_snapshot(db, req['destination'])
                    retained = []
                    if (state.get('itinerary_change') or {}).get('replan_days'):
                        from app.models.scenic_evidence import ToolScenicEvidence
                        for hit in state.get('knowledge', {}).get('sources', []):
                            if hit.get('kind') != 'tool_attraction':
                                continue
                            saved = db.get(ToolScenicEvidence, hit.get('source_id'))
                            if saved and saved.city == req['destination'] and saved.evidence == hit:
                                retained.append(saved.evidence)
                try:
                    local = grounded_catalog(current_catalog, result, req['destination'])
                except AgentError:
                    local = []
                instruction = ' '.join([req.get('notes', ''), (state.get('itinerary_change') or {}).get('instruction', '')])
                requested = (state.get('itinerary_change') or {}).get('add_attraction_names') or []
                cache_key = (req['destination'], req['days'], instruction, tuple(requested), tuple(req.get('interests', [])))
                # 本地证据足够时，或已进入 150 秒成稿窗口，跳过非关键实时补采。
                remaining = runtime.remaining()
                if local and not requested and (remaining is None or remaining <= 30):
                    return {'catalog': current_catalog, 'knowledge': {**result,
                        'status': 'ready', 'storage': 'pgvector', 'sources': result.get('sources', []),
                        'notice': '本地景点资料已足够，已跳过非关键实时补采。'}}
                if cache_key not in scenic_queries:
                    scenic_queries[cache_key] = await ScenicDiscoveryTool(gateway).query(
                        {**req, 'search_terms': ' '.join(requested)[:100]}, [r['name'] for r in current_catalog])
                tool_report, places = scenic_queries[cache_key]
                with factory() as db:
                    require_ready_city(db, req['destination'])
                    # Run-local reuse prevents repeated snapshots during ReAct repair.
                    if cache_key not in scenic_snapshots:
                        scenic_snapshots[cache_key] = persist_places(db, req['destination'], places)
                        db.commit()
                    evidence = list({row['source_id']:row for row in [*retained, *scenic_snapshots[cache_key]]}.values())
                records = [catalog_from_evidence(row) for row in evidence]
                hits = [*((result.get('sources') or []) if local else []), *evidence]
                status = 'ready' if local or records else result.get('status', 'empty')
                storage = 'mixed' if local and records else 'live_tools' if records else result.get('storage', 'pgvector')
                return {'catalog': [*current_catalog, *records], 'knowledge': {**result,
                    'status': status, 'storage': storage, 'sources': hits, 'tool_report': tool_report,
                    'notice': '本地景点以检索版本为准；补充景点来自实时工具并核验同城位置，未知资料不补造。' if evidence else result.get('notice', '')}}
            scenic_queries, scenic_snapshots = {}, {}
            async def prepare_requirements(req):
                with factory() as db:
                    req = dict(req)
                    _, current_policy = runtime_config(db)
                    if not current_policy.generation_enabled or req['days'] > current_policy.max_days:
                        raise AgentError('当前系统未开放该行程，请调整天数或稍后重试')
                    try:
                        req['destination'] = require_ready_city(db, req['destination'])
                    except HTTPException as error:
                        raise AgentError(str(error.detail)) from None
                    if req.get('origin'):
                        city = domestic_city(req['origin'], db)
                        if not city:
                            raise AgentError('未识别出发城市，请确认中国境内城市名称')
                        req['origin'] = city
                    current = locked_run(db, run_id)
                    if not owns_execution(db, current):
                        raise asyncio.CancelledError()
                    current.region, current.requirements = req['destination'], req
                    db.commit()
                    return {'requirements': req, 'catalog': catalog_snapshot(db, req['destination'])}
            runtime = GraphRuntime(structured_model, forecast, emit,
                configured.agent_max_revisions, configured.agent_node_timeout_seconds, mcp=gateway,
                retrieve_knowledge=retrieve_scenic_evidence, event_tool=TravelEventTools.from_config(configured),
                prepare_requirements=prepare_requirements, max_node_retries=configured.agent_node_max_retries,
                itinerary_max_replans=configured.agent_itinerary_max_replans,
                max_clarifications=configured.agent_max_clarifications,
                total_timeout=configured.agent_timeout_seconds, food_policy=configured.agent_food_policy,
                routing_policy=configured.agent_route_policy, expense_policy=configured.agent_cost_policy,
                execution_limits=configured.agent_execution_policy)
            if resume:
                with factory() as db:
                    measured = latest_run_event(db, run_id, 'route_observations')
                    if measured:
                        runtime.itinerary_observations = measured.payload
            # Preparation and checkpoint loading share the configured deadline.
            runtime.begin_deadline(began_at)
            await emit('runtime_config', runtime.metadata())
            runtime.supplement_knowledge = supplement_scenic_evidence
            from app.services.scenic_photos import enrich_photos
            async def load_scenic_photos(city, attractions):
                return await enrich_photos(factory, configured, city, attractions, gateway=gateway)
            runtime.load_scenic_photos = load_scenic_photos
            from app.services.guide_media import GuideMediaService
            runtime.enrich_guide_media = GuideMediaService(factory, configured, gateway=gateway).enrich
            runtime.max_travel_days = policy.max_days
            async with asyncio.timeout(max(.1, runtime.remaining() or .1)):
                from app.services.scenic_grounding import validate_grounded_plan
                owner_thread = checkpoint_thread_id(run.user_id, run.thread_id or str(run.id), run.id)
                checkpoint_started = perf_counter()
                saver = await get_checkpointer(factory.kw['bind'].url.render_as_string(hide_password=False))
                system = TravelAgentSystem(runtime, saver)
                graph_input = {'requirements': requirements, 'catalog': catalog,
                    'memory_context': memory_context, 'user_change': run.user_change, 'revision': 0,
                    'specialist_memory': specialist_memory, 'travel_tasks': {}, 'specialist_decisions': {},
                    'repair_cycle': 0,
                    'reflection': {}, 'reflection_history': {},
                    'monitor_events': run.monitor_events, 'event_replans': 0,
                    'user_input': run.user_input, **(run.workflow_options or {})}
                if (run.user_change or run.monitor_events) and not resume:
                    with factory() as db:
                        previous_run = db.scalar(select(AgentRun).where(
                            AgentRun.user_id == run.user_id, AgentRun.thread_id == run.thread_id,
                            AgentRun.region == run.region,
                            AgentRun.status == 'succeeded', AgentRun.id != run.id,
                        ).order_by(AgentRun.id.desc()).limit(1))
                        previous_run_id = previous_run.id if previous_run else None
                    if previous_run_id is None:
                        raise AgentError('找不到该会话中可调整的已完成攻略')
                    previous_thread = checkpoint_thread_id(run.user_id, run.thread_id or str(run.id), previous_run_id)
                    previous_graph = await system.graph_for(previous_thread)
                    checkpoint = await previous_graph.aget_state({'configurable': {'thread_id': previous_thread}})
                    if not checkpoint.values:
                        raise AgentError('会话记忆已过期，无法恢复原攻略；请重新生成')
                    graph_input = dict(checkpoint.values) | graph_input | {'node_records': {}}
                if resume:
                    graph = await system.graph_for(owner_thread)
                    snapshot = await graph.aget_state({'configurable': {'thread_id': owner_thread}})
                    if not snapshot.values or (not snapshot.next and not snapshot.values.get('final')):
                        raise AgentError('没有可继续执行的中间检查点，请重新生成')
                    if snapshot.values.get('requirements', {}).get('destination') != run.region:
                        raise AgentError('会话目的地与授权运行地区不一致，无法继续')
                    if snapshot.values.get('requirements', {}).get('days', 0) > policy.max_days:
                        raise AgentError('已保存行程天数超过当前系统限制，请调整需求')
                record_elapsed('checkpoint_prepare_ms', checkpoint_started, timing)
                graph_started = perf_counter()
                result = (snapshot.values if resume and not snapshot.next else
                          await system.invoke(None if resume else graph_input, thread_id=owner_thread,
                                              resume=resume, resume_value=resume_value, timeout=runtime.total_timeout))
                record_elapsed('graph_ms', graph_started, timing)
            if result.get('__interrupt__'):
                pending = result['__interrupt__'][0].value
                with factory() as db:
                    current = locked_run(db, run_id)
                    if owns_execution(db, current):
                        current.status = 'awaiting_approval' if pending['kind'] == 'approval' else 'awaiting_input'
                        current.pending_input = pending
                        append_event(db, run_id, 'awaiting_input', {'run_id': run_id, **pending})
                        db.commit()
                return
            from app.agents.nodes.writer_node import require_passing_review
            require_passing_review(result)
            save_started = perf_counter()
            with factory() as db:
                db.scalar(select(User.id).where(User.id == run.user_id).with_for_update())
                run = locked_run(db, run_id)
                if not owns_execution(db, run):
                    return
                account = db.get(User, run.user_id)
                if not account or account.status != 'active' or 'plan.generate' not in permissions(account):
                    raise AgentError('账号权限已变化，未保存本次生成结果')
                final = validate_guide_catalog(db, result['final'])
                validate_grounded_plan(db, final, EmbeddingProvider(configured).profile,
                                       scenic_ttl_seconds=configured.agent_execution_policy.scenic_evidence_ttl_seconds)
                final['agentRunId'], final['conversationId'] = run.id, run.thread_id
                run.requirements = final['requirements']
                run.pending_input = None
                final['executionMetrics'] = {**summarize_execution(result), '_run': {
                    **runtime.metadata(), **timing}}
                doc = GuideDocument(owner_id=run.user_id, title=final['title'], region=run.region, payload=final, status='draft')
                db.add(doc)
                db.flush()
                final = {**final, 'id': f'guide-{doc.id}'}
                run.guide_document_id, run.status, run.outcome = doc.id, 'succeeded', final['quality']
                run.finished_at = datetime.now(UTC)
                from app.services.tourism_events import record_generated
                record_generated(db, db.get(User, run.user_id), doc, f'run:{run_id}')
                db.add(AuditLog(operator_id=run.user_id, action='agent_plan_saved', resource=f'guide:{doc.id};run:{run_id}'))
                final['executionMetrics']['_run'].update(
                    save_prepare_ms=round((perf_counter()-save_started)*1000),
                    elapsed_before_commit_ms=round((monotonic()-began_at)*1000))
                doc.payload = final
                save_specialists(db, run.id, result, runtime.execution_limits)
                # Atomic guide, terminal run and final event: a reconnect cannot see half a result.
                append_event(db, run_id, 'result', {'run_id': run_id, 'document_id': doc.id, 'quality': run.outcome, 'plan': final})
                db.commit()
            logger.info('Agent run saved: run_id=%d elapsed_ms=%d save_ms=%d queue_ms=%d',
                        run_id, round((monotonic()-began_at)*1000),
                        round((perf_counter()-save_started)*1000), timing['queue_ms'])
        except (Exception, asyncio.CancelledError) as error:
            cancelled = isinstance(error, asyncio.CancelledError)
            code = 'run_timeout' if isinstance(error, TimeoutError) else getattr(error, 'code', None)
            if not cancelled:
                logger.warning('旅行运行失败 run_id=%s stage=%s code=%s', run_id,
                               getattr(error, 'stage', None), code, exc_info=True)
            message = str(error.detail) if isinstance(error, HTTPException) else str(error) if isinstance(error, AgentError) else '任务已停止或服务重启，可重新生成' if cancelled else '生成超时，请缩短行程后重试' if isinstance(error, TimeoutError) else '生成失败，未保存不完整攻略，请稍后重试'
            with factory() as db:
                run = locked_run(db, run_id)
                if owns_execution(db, run) or (execution_id is None and run and run.status == 'pending'):
                    run.status, run.outcome = ('cancelled', 'cancelled') if cancelled else ('failed', 'failed')
                    from app.agents.services.presentation import public_text
                    message = public_text(message, '规划暂未完成，请稍后重试；如仍失败，请调整日期、景点或预算。')
                    run.error_message, run.finished_at = message, datetime.now(UTC)
                    for log in db.scalars(select(AgentExecutionLog).where(AgentExecutionLog.run_id == run_id, AgentExecutionLog.status == 'running')):
                        log.status, log.output_summary = run.status, message
                    append_event(db, run_id, 'cancelled' if cancelled else 'failure', {'run_id': run_id, 'message': message,
                        'stage': getattr(error, 'stage', None), 'code': code,
                        'issues': getattr(error, 'issues', []), 'error_type': type(error).__name__})
                    db.commit()
        finally:
            current_deadline.reset(deadline_token)
            if gateway is not None:
                await gateway.close()
            if provider_client is not None:
                await provider_client.aclose()


manager = RunManager()


def recover_interrupted(engine):
    """Do not pretend to resume a model call without a durable checkpoint/worker."""
    factory = sessionmaker(bind=engine)
    with factory() as db:
        for run in db.scalars(select(AgentRun).where(AgentRun.request_key.is_not(None),
                AgentRun.status.in_(ACTIVE)).order_by(AgentRun.id).with_for_update(skip_locked=True)):
            run.status, run.outcome = 'failed', 'interrupted'
            run.finished_at, run.error_message = datetime.now(UTC), '服务重启中断了任务，请重新生成'
            append_event(db, run.id, 'failure', {'run_id': run.id, 'message': run.error_message})
            for log in db.scalars(select(AgentExecutionLog).where(AgentExecutionLog.run_id == run.id, AgentExecutionLog.status == 'running')):
                log.status, log.output_summary = 'failed', run.error_message
        db.commit()
