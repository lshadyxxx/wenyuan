import asyncio
import json
import time
from types import SimpleNamespace

from app.modules.retrieval_agent.contracts import RetrievalDeps, RetrievalRequest
from app.modules.retrieval_agent.graph import run_retrieval
from support.indexing import world
from support.qa import ready, FakeModels


class RetrievalModel(FakeModels):
    async def invoke(self, messages, *, max_output_tokens=None):
        value = json.loads(messages[-1].content)
        if 'max_subqueries' in value:
            return json.dumps({'standalone_question':value['question'], 'complexity':'complex',
                'subqueries':[{'text':'退货原包装','hyde':False},{'text':'购买凭证','hyde':False}]})
        if 'sentences' in value:
            return json.dumps({'selected':[row['id'] for row in value['sentences']]})
        return json.dumps({'insufficient':['q2'],'queries':['购买凭证补充规则']})


def test_evidence_mode_scoped_original_strips_and_one_supplement(world, tmp_path):
    _, _, _, search = ready(world, tmp_path)
    settings = world[4]
    settings.qa_chat_budget_admission = 'bounded'
    model = RetrievalModel()
    calls = []
    def observed(settings, query, vector, ids, limit):
        calls.append((query, ids))
        return search(settings,query,vector,ids,limit)
    async def run():
        return await run_retrieval(RetrievalRequest(question='退货原包装和购买凭证有哪些规则？',
            kb_ids=[world[3]],deadline=time.monotonic()+120),mode='evidence',
            deps=RetrievalDeps(settings,model,world[0].app.state.session_factory,observed))
    pack = asyncio.run(run())
    assert pack.items and all(item['knowledge_base_id'] == world[3] for item in pack.items)
    assert all(strip in item['text'] for item in pack.items for strip in item['strips'])
    assert len(pack.subqueries) == 2
    assert sum(query == '购买凭证补充规则' for query, _ in calls) == 1
    assert all(ids == [world[3]] for _, ids in calls)
    assert len([node for node in pack.trace if node['node'] == 'supplement']) == 1


def test_analyze_failure_falls_back_to_original_and_rerank_degrades(world,tmp_path):
    _, _, _, search = ready(world,tmp_path)
    settings = world[4]
    settings.qa_chat_budget_admission = 'bounded'
    settings.rerank_model_base_url = 'https://fixture.invalid'
    settings.rerank_model_name = 'fixture'
    settings.rerank_model_api_key = 'fixture'
    class Broken(RetrievalModel):
        async def invoke(self,*args,**kwargs):
            raise ValueError('invalid response')
        async def rerank(self,*args,**kwargs):
            raise ValueError('provider unavailable')
    async def run():
        return await run_retrieval(RetrievalRequest(question='原问题',kb_ids=[world[3]],
            deadline=time.monotonic()+90),mode='evidence',
            deps=RetrievalDeps(settings,Broken(),world[0].app.state.session_factory,search))
    pack=asyncio.run(run())
    assert pack.standalone_question == '原问题'
    assert {'analyze_failed','rerank_fallback','refine_failed'} <= set(pack.notices)
    assert pack.items


def test_answer_mode_defers_refinement_only_for_application_review(world, tmp_path):
    _, _, _, search = ready(world, tmp_path)
    settings = world[4]
    settings.qa_chat_budget_admission = 'bounded'
    async def run():
        return await run_retrieval(RetrievalRequest(question='退货规则', standalone_question='退货规则',
            kb_ids=[world[3]], deadline=time.monotonic()+90, defer_refine=True), mode='answer',
            deps=RetrievalDeps(settings, RetrievalModel(), world[0].app.state.session_factory, search))
    pack = asyncio.run(run())
    assert pack.items
    assert all(row['model_calls'] == 0 for row in pack.trace)
    assert next(row for row in pack.trace if row['node'] == 'refine')['skipped']
