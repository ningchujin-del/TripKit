"""管理员智能体"""
import json
import logging
from pathlib import Path
from typing import TypedDict
from fastapi import HTTPException
from pydantic import ValidationError
from langgraph.graph import END, START, StateGraph
from app.agents.schemas.admin_operations import AdminOperationPlan
from app.agents.tools.admin_management import TOOLS, ToolClarification
from app.agents.services.model_adapter import StructuredModelAdapter
from app.agents.services.observations import DecisionRecord

logger = logging.getLogger(__name__)


class AdminAgentState(TypedDict, total=False):
    instruction: str
    context: dict
    history: list
    plan: dict
    results: list
    seen: list
    rounds: int
    response: dict


def summarize(results, clarification=''):
    lines = [row['summary'] for row in results if row.get('summary')]
    if clarification:
        lines.append(clarification)
    return dict(reply='\n\n'.join(lines) or '请说明需要查询、采集或修改的具体资料。',
                results=results, needs_clarification=bool(clarification) or any(r['status']=='needs_input' for r in results),
                changed=sorted({r['changed'] for r in results if r.get('changed') and r['status']=='succeeded'}))


class AdminManagementAgent:
    name = 'AdminManagement'

    def __init__(self, llm, tools, catalog, progress):
        self.llm, self.tools, self.catalog, self.progress = StructuredModelAdapter.wrap(llm), tools, catalog, progress
        graph = StateGraph(AdminAgentState)
        graph.add_node('plan',self.plan)
        graph.add_node('execute',self.execute)
        graph.add_node('respond',self.respond)
        graph.add_edge(START,'plan')
        graph.add_conditional_edges('plan',lambda s:'execute' if s['plan']['actions'] else 'respond')
        graph.add_conditional_edges('execute',self.after_tools)
        graph.add_edge('respond',END)
        self.graph = graph.compile()

    async def invoke(self, instruction, context, history):
        return await self.graph.ainvoke(dict(instruction=instruction,context=context,history=history,
            results=[],seen=[],rounds=0), {'recursion_limit':12})

    async def plan(self, state):
        await self.progress('phase',dict(message='正在理解指令并选择管理工具'))
        prompt = (Path(__file__).resolve().parents[1]/'prompts'/'admin_operations.txt').read_text(encoding='utf-8')
        data = dict(instruction=state['instruction'],context=state['context'],history=state['history'],
                    available_actions=self.catalog,previous_results=state['results'])
        plan = await self.llm.structured(self.name, prompt, data, AdminOperationPlan)
        if not isinstance(plan,AdminOperationPlan):
            plan = AdminOperationPlan.model_validate(plan)
        return {'plan':plan.model_dump(mode='json'),'rounds':state['rounds']+1}

    async def execute(self, state):
        results, seen = list(state['results']),list(state['seen'])
        allowed = {row['name'] for row in self.catalog}
        for action in state['plan']['actions']:
            if len(results) >= 4:
                break
            name,args = action['name'],action['arguments']
            signature = json.dumps([name,args],sort_keys=True,ensure_ascii=False)
            if signature in seen:
                continue
            seen.append(signature)
            label = TOOLS[name].label
            step = dict(id=len(results)+1,name=name,label=label,status='running',summary='正在'+label)
            await self.progress('step',step)
            try:
                if name not in allowed:
                    raise HTTPException(403,'当前账号没有此工具权限')
                value = await self.tools.execute(name,args)
                step = {**step,**value,'status':'succeeded'}
            except ToolClarification as error:
                step.update(status='needs_input',summary=str(error),items=error.items)
            except HTTPException as error:
                step.update(status='failed',summary=str(error.detail),code=error.status_code)
            except (ValueError,ValidationError):
                step.update(status='needs_input',summary='操作参数未通过校验，请提供准确的景点编号和字段新值。')
            except Exception as error:
                logger.warning('Admin tool failed: name=%s error_type=%s',name,type(error).__name__)
                step.update(status='failed',summary=label+'暂未完成，请稍后查询状态或重新说明需求。')
            action = ('accept' if step['status'] == 'succeeded' else 'clarify'
                      if step['status'] == 'needs_input' else 'degrade')
            step['decision'] = DecisionRecord(decision=action, reason=step['summary'],
                evidence=[{'source': name, 'status': step['status'], 'step': step['id']}],
                scope={'action': name, 'writes': TOOLS[name].writes},
                next_step='按实际回执决定是否继续或请求补充').model_dump(mode='json')
            # 每一步执行后立即保存回执，以便重连时准确显示哪些写操作已经执行。
            step = json.loads(json.dumps(step,ensure_ascii=False,default=str))
            await self.progress('step',step)
            results.append(step)
            if step['status']=='needs_input':
                break
        return {'results':results,'seen':seen}

    @staticmethod
    def after_tools(state):
        results = state['results']
        # 限制 ReAct 的执行轮数，并禁止重放已成功的写操作。
        # 读操作失败可以尝试一次备用计划，指令有歧义时直接请用户澄清。
        retry = (state['rounds'] < 2 and len(results) < 4 and results
                 and results[-1]['status']=='failed'
                 and not any(TOOLS[r['name']].writes for r in results))
        return 'plan' if retry else 'respond'

    async def respond(self, state):
        result = summarize(state['results'],state['plan'].get('clarification',''))
        receipts = result['results']
        action = ('clarify' if result['needs_clarification'] else 'degrade'
                  if any(row['status'] != 'succeeded' for row in receipts) else 'accept')
        result['decision'] = DecisionRecord(decision=action,
            reason='管理操作按实际回执汇总',
            evidence=[{'source': row['name'], 'status': row['status'], 'step': row['id']} for row in receipts],
            scope={'rounds': state['rounds']}, next_step='结束本轮操作并保留会话回执').model_dump(mode='json')
        return {'response': result}
