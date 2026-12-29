"""地方管理员-景点收集智能体"""
import asyncio
from pathlib import Path
from typing import TypedDict

from langgraph.graph import END, START, StateGraph

from app.agents.provider import AgentError
from app.agents.schemas.scenic_collection import CollectionPlan
from app.agents.services.model_adapter import StructuredModelAdapter
from app.agents.services.observations import DecisionRecord
from app.agents.tools.douyin_mcp import normalize_name
from app.agents.tools.scenic_collection_tools import ScenicCollectionTools
from app.core.agent_policy import CollectionPolicy
from app.services.amap_service import AMAP_POI_QUOTA_CODE, AMAP_POI_QUOTA_NOTICE


class CollectionState(TypedDict, total=False):
    city: str
    instruction: str
    limit: int
    known: list[str]
    plan: dict
    available: list[str]
    candidates: list[dict]
    reports: list[dict]
    decisions: list[dict]
    entries: list[dict]
    rejected: list[dict]


class ScenicCollectionAgent:
    name = 'ScenicCollection'

    def __init__(self, gateway, *, tools=None, progress=None):
        self.tools = tools or ScenicCollectionTools(gateway)
        self.progress = progress
        self.policy = getattr(gateway.config, 'agent_collection_policy', None) or CollectionPolicy()
        self.model = StructuredModelAdapter.wrap(gateway.model)

    async def emit(self, phase, message, **values):
        if self.progress:
            await self.progress(phase, message, values)

    async def plan(self, state):
        available = self.tools.available_providers(self.policy)
        if not set(available)-{'crawler'}:
            raise AgentError('当前城市没有可用的景点发现工具')
        prompt = (Path(__file__).resolve().parents[1]/'prompts'/'scenic_collection.txt').read_text(encoding='utf-8')
        result = await self.model.structured(self.name, prompt, {'authorized_city': state['city'],
            'instruction': state['instruction'], 'max_attractions': state['limit'], 'available_providers': available,
            'audience_policy': self.policy.audience, 'known_place_count': len(state['known'])}, CollectionPlan)
        plan = CollectionPlan.model_validate(result).model_dump()
        if normalize_name(plan['requested_city']) != normalize_name(state['city']):
            raise AgentError('只能采集并导入当前管理员管辖城市的景点，请修改需求')
        plan['amount'] = min(plan['amount'], state['limit'])
        plan['keywords'] = list(dict.fromkeys(term[:80].strip() for term in plan['keywords'] if term.strip()))
        if not plan['keywords']:
            raise AgentError('请输入可用于检索的景点名称或采集主题')
        plan['providers'] = list(dict.fromkeys(provider for provider in plan['providers'] if provider in available))
        if not set(plan['providers'])-{'crawler'}:
            plan['providers'].append(next(name for name in available if name != 'crawler'))
        await self.emit('plan', '已拆解采集任务，按来源能力检索本市景点', plan=plan)
        return {'plan': plan, 'available': available}

    async def discover(self, state):
        found, reports, decisions = [], [], []
        seen = {normalize_name(value) for value in state['known']}
        plan = state['plan']
        providers = [name for name in plan['providers'] if name != 'crawler']
        alternates = [name for name in state['available'] if name not in providers and name != 'crawler']
        searches = [(term, providers) for term in plan['keywords']]
        if alternates:
            searches.insert(1, (plan['keywords'][0], alternates))
        quota_exhausted = False
        for index, (term, sources) in enumerate(searches[:self.policy.max_discovery_rounds]):
            if len(found) >= plan['amount']:
                break
            if index:
                action = 'switch_tool' if sources != searches[index-1][1] else 'retry'
                decision = DecisionRecord(decision=action, reason='当前已核验候选覆盖不足',
                    evidence=[{'source': 'scenic.discover', 'status': reports[-1].get('status'),
                               'candidate_count': len(found)}], scope={'city': state['city']},
                    next_step='查询尚未尝试的关键词或来源').model_dump(mode='json')
                decisions.append(decision)
                await self.emit('discover', '已核验候选不足，继续查询其他主题或来源', decision=decision)
            report, rows = await self.tools.discover(state['city'], term, sources, state['known'], plan['amount'])
            reports.append({key: report.get(key) for key in ('status', 'notice', 'reports', 'fetched_at')})
            for row in rows:
                key = normalize_name(row['name'])
                if key not in seen and normalize_name(row['city']) == normalize_name(state['city']):
                    seen.add(key)
                    found.append(row)
            quota_exhausted = any(item.get('service') == 'amap' and item.get('error_code') == AMAP_POI_QUOTA_CODE
                                  for item in report.get('reports', []))
            if quota_exhausted:
                break  # Web and video candidates also require a place lookup before import.
        if not found:
            reason = AMAP_POI_QUOTA_NOTICE if quota_exhausted else '没有可核验的新同城景点'
            decision = DecisionRecord(decision='stop', reason=reason,
                evidence=[{'source': 'scenic.discover', 'status': report.get('status')} for report in reports],
                scope={'city': state['city']},
                next_step='配额恢复后重试' if quota_exhausted else '请调整采集主题').model_dump(mode='json')
            await self.emit('discover', reason, decision=decision)
            if quota_exhausted:
                raise AgentError(reason, stage='discover', code='amap_poi_quota_exhausted')
            raise AgentError('未检索到可核验的本市新景点；已有景点已跳过，请调整主题或稍后重试')
        await self.emit('discover', f'已取得{len(found)}个同城候选地点，正在补充原文和图片', count=len(found))
        return {'candidates': found[:plan['amount']+self.policy.candidate_slack], 'reports': reports, 'decisions': decisions}

    async def enrich(self, state):
        semaphore = asyncio.Semaphore(self.policy.concurrency)

        async def one(point):
            async with semaphore:
                try:
                    async with asyncio.timeout(self.policy.enrich_timeout):
                        result = await self.tools.enrich(point, state['plan']['providers'])
                except Exception:
                    result = {**point, 'rejected': '资料或图片读取失败，未导入'}
                return result

        rows = await asyncio.gather(*(one(point) for point in state['candidates']))
        entries = [row for row in rows if not row.get('rejected')][:state['plan']['amount']]
        rejected = [{'name': row['name'], 'reason': row['rejected']} for row in rows if row.get('rejected')]
        action = 'stop' if not entries else 'degrade' if len(entries) < state['plan']['amount'] else 'accept'
        decision = DecisionRecord(decision=action, reason='按实际位置、图片与出处校验候选',
            evidence=[{'source': 'scenic.enrich', 'accepted': len(entries), 'rejected': len(rejected)}],
            scope={'city': state['city']}, next_step='交由服务层复核权限并保存合格资料' if entries else '结束采集'
        ).model_dump(mode='json')
        await self.emit('enrich', f'已核验 {len(entries)} 个景点，{len(rejected)} 个未通过', decision=decision)
        if not entries:
            raise AgentError('候选景点未取得完整的来源图片与位置，未导入无图或无来源的资料')
        return {'entries': entries, 'rejected': rejected, 'decisions': [*state['decisions'], decision]}

    async def execute(self, *, city, instruction, limit=5, known=()):
        graph = StateGraph(CollectionState)
        for name in ('plan', 'discover', 'enrich'):
            graph.add_node(name, getattr(self, name))
        graph.add_edge(START, 'plan')
        graph.add_edge('plan', 'discover')
        graph.add_edge('discover', 'enrich')
        graph.add_edge('enrich', END)
        async with asyncio.timeout(self.policy.total_timeout):
            return await graph.compile().ainvoke({'city': city, 'instruction': instruction,
                'limit': min(10, max(1, limit)), 'known': list(known)}, {'recursion_limit': 8})
