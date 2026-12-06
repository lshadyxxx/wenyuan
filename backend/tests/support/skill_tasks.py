import json
from uuid import uuid4
from langchain_core.messages import AIMessage
from sqlalchemy import select
from sqlalchemy.orm import Session
from app.modules.capabilities.models import CapabilityEntry
from support.qa import ready, FakeModels


def setup(world, tmp_path):
    _, _, _, search = ready(world, tmp_path)
    world[4].qa_routing_policy = 'foundation_v1'
    world[4].qa_chat_budget_admission = 'bounded'
    world[4].qa_compaction_enabled = False
    with Session(world[2]) as db, db.begin():
        skills = db.scalars(select(CapabilityEntry).where(CapabilityEntry.source == 'skill')).all()
        for name in {name for skill in skills for name in skill.manifest['tools']}:
            db.add(CapabilityEntry(id=uuid4(), source='mcp', name=name, server_id=name.split('.', 1)[0],
                access='read', status='registered', manifest={'inputSchema': {'type':'object'}}))
        ids = {skill.name: str(skill.id) for skill in skills}
    sid = world[0].post('/api/v1/sessions', json={}).json()['id']
    payload = dict(request_id=str(uuid4()), question='核算 LAMP-001 美国站利润',
        skill_id=ids['new-product-profit'])
    return sid, payload, search, ids


class TaskModel(FakeModels):
    def __init__(self, patch=None, relation='continue', tool_calls=None):
        super().__init__()
        self.patch = patch or {'sku':'LAMP-001', 'site':'demomart-us'}
        self.relation = relation
        self.tool_calls = list(tool_calls or [])
        self.tool_rounds = 0

    async def supports_native_tools(self):
        return True

    async def invoke(self, messages, **kwargs):
        data = json.loads(messages[-1].content)
        if data.get('purpose') == 'skill_intent':
            q = data['question']
            intent = 'consult' if ('核算 LAMP' not in q and any(x in q for x in ('怎么用','能做什么','介绍','功能'))) else ('start' if not data.get('current_task') else self.relation)
            return json.dumps({'intent': {'exit':'unrelated'}.get(intent,intent)})
        if data.get('purpose') == 'skill_consult':
            return '使用方法：提供商品 SKU、平台站点和售价；缺少条件可以在当前表单补充。'
        if data.get('purpose') == 'skill_relation':
            return json.dumps({'relation':self.relation, 'skill_id':data.get('suggested_skill_id'),
                'reason':'controlled relation'})
        return json.dumps(self.patch)

    async def invoke_tools(self, messages, tools, **kwargs):
        self.tool_rounds += 1
        return self.tool_calls.pop(0) if self.tool_calls else AIMessage(content='完成取数。')
