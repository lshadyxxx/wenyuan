"""Ten fixed nodes with one bounded supplement round."""
import asyncio
import json
import re
import time
from langchain_core.messages import HumanMessage, AIMessage, SystemMessage
from langgraph.graph import StateGraph, START, END
from typing import TypedDict
from app.core.qa_errors import QAFailure
from app.integrations.models.chat_budget import inspect_budget, require_budget
from app.modules.qa import retrieval
from app.modules.retrieval_agent.contracts import EvidencePack
from app.modules.retrieval_agent import prompts
from app.modules.telemetry.context import span_purpose

PURPOSES = {prompts.ANALYZE: 'retrieval_analyze', prompts.HYDE: 'retrieval_hyde',
    prompts.REFINE: 'retrieval_refine', prompts.JUDGE: 'retrieval_judge'}


class State(TypedDict, total=False):
    records: list
    pack: object


class RetrievalNodes:
    def __init__(self, request, deps):
        self.request, self.deps = request, deps
        self.settings, self.models = deps.settings, deps.models
        self.question = request.standalone_question or request.question
        self.complexity, self.queries, self.records = 'simple', [], []
        self.routes, self.query_hits, self.strips = [], {}, {}
        self.notices, self.trace, self.insufficient, self.supplement_queries = [], [], [], []
        self.supplemented = False
        self.calls = 0

    def remaining(self):
        return max(0, min(self.settings.retrieval_stage_timeout_seconds, self.request.deadline - time.monotonic()))

    async def model(self, system, value):
        messages = [SystemMessage(content=system), HumanMessage(content=json.dumps(value, ensure_ascii=False))]
        report = await inspect_budget(self.models, self.settings, messages, purpose='rewrite')
        require_budget(report)
        self.calls += 1
        # Inside a Skill the retrieval purpose replaces the outer one; the dispatch id is kept.
        with span_purpose(PURPOSES.get(system, 'unlabeled')):
            result = await asyncio.wait_for(self.models.invoke(messages, max_output_tokens=self.settings.qa_rewrite_output_max_tokens), self.remaining())
        text = result if isinstance(result, str) else result.content
        return json.loads(text.strip().removeprefix('```json').removeprefix('```').removesuffix('```').strip())

    def node(self, name):
        async def wrapped(state):
            started, calls = time.monotonic(), self.calls
            value = await getattr(self, name)()
            self.trace.append(dict(node=name, elapsed_ms=round((time.monotonic()-started)*1000),
                model_calls=self.calls-calls, skipped=value is False))
            return {'records': self.records, **(value if isinstance(value, dict) else {})}
        return wrapped

    async def analyze(self):
        self.queries = [{'id': 'q1', 'text': self.question, 'hyde_used': False, 'hyde_requested': False}]
        if self.request.standalone_question and len(self.question) <= 80:
            return False
        try:
            value = await self.model(prompts.ANALYZE, {'question': self.request.question, 'history': self.request.history[-5:],
                'max_subqueries': self.settings.retrieval_max_subqueries})
            question = value.get('standalone_question')
            if isinstance(question, str) and 0 < len(question) <= 4000:
                self.question = question
            self.complexity = 'complex' if value.get('complexity') == 'complex' else 'simple'
            queries = value.get('subqueries', [])[:self.settings.retrieval_max_subqueries]
            parsed = [{'id': f'q{index+1}', 'text': item['text'], 'hyde_used': False,
                'hyde_requested': item.get('hyde') is True and self.complexity == 'complex'}
                for index, item in enumerate(queries) if isinstance(item, dict) and isinstance(item.get('text'), str) and 0 < len(item['text']) <= 4000]
            if parsed:
                self.queries = parsed
        except Exception:
            self.question = self.request.question
            self.queries = [{'id': 'q1', 'text': self.question, 'hyde_used': False, 'hyde_requested': False}]
            self.notices.append('analyze_failed')

    async def hyde(self):
        if not self.settings.retrieval_hyde_enabled:
            return False
        async def generate(query):
            if query['hyde_requested']:
                try:
                    value = await self.model(prompts.HYDE, {'question': query['text']})
                    if isinstance(value.get('text'), str) and value['text']:
                        query['hyde_text'], query['hyde_used'] = value['text'][:2000], True
                except Exception:
                    self.notices.append('hyde_failed')
        await asyncio.gather(*(generate(query) for query in self.queries))
        return None if any(query['hyde_used'] for query in self.queries) else False

    async def search(self):
        search = self.deps.search or retrieval.search
        limit = min(150 * len(self.request.kb_ids), 500)
        async def query_one(query):
            vector = await asyncio.wait_for(self.models.embed(query['text']), self.remaining())
            routes = await asyncio.wait_for(asyncio.to_thread(search, self.settings, query['text'], vector, self.request.kb_ids, limit), self.remaining())
            if query.get('hyde_text'):
                vector = await asyncio.wait_for(self.models.embed(query['hyde_text']), self.remaining())
                hyde_routes = await asyncio.wait_for(asyncio.to_thread(search, self.settings, query['text'], vector, self.request.kb_ids, limit), self.remaining())
                routes.append(hyde_routes[0])
            return query, routes
        results = await asyncio.gather(*(query_one(query) for query in self.queries), return_exceptions=True)
        self.routes, self.query_hits = [], {}
        for result in results:
            if isinstance(result, BaseException):
                continue
            query, routes = result
            self.query_hits[query['id']] = {str(hit['id']) for route in routes for hit in route}
            self.routes.extend(routes)
        if not self.query_hits:
            raise QAFailure('retrieval_unavailable', '检索服务暂时不可用。')

    async def fuse(self):
        async with self.deps.session_factory() as db:
            self.records = await retrieval.qualify(db, retrieval.fuse(self.routes), self.request.kb_ids, self.settings)
        for record in self.records:
            record['subquery_ids'] = [key for key, hits in self.query_hits.items() if record['id'] in hits]
        self.records = self.records[:120]

    async def rerank(self):
        if not self.records:
            return False
        configured = all((self.settings.rerank_model_base_url, self.settings.rerank_model_name, self.settings.rerank_model_api_key))
        if not configured:
            self.notices.append('rerank_not_configured')
            return False
        selected = {}
        for query in self.queries:
            candidates = [dict(record) for record in self.records if query['id'] in record['subquery_ids']]
            try:
                ranked = await asyncio.wait_for(self.models.rerank(query['text'], candidates), self.remaining())
            except Exception:
                ranked = candidates
                self.notices.append('rerank_fallback')
            for record in ranked[:30]:
                previous = selected.get(record['id'])
                if previous is None or (record.get('rerank_rank') or 999) < (previous.get('rerank_rank') or 999):
                    selected[record['id']] = record
        self.records = sorted(selected.values(), key=lambda record: (record.get('rerank_rank') or record.get('rrf_rank') or 999))

    async def refine(self):
        if self.request.defer_refine and self.request.purpose == 'kb_qa' and self.complexity == 'simple':
            return False
        threshold = self.settings.retrieval_refine_skip_score
        score = max((record.get('rerank_score') or 0 for record in self.records), default=0)
        if self.complexity == 'simple' and threshold is not None and score >= threshold:
            return False
        if not self.records:
            return False
        candidates, originals = [], {}
        top = self.records[:self.settings.retrieval_refine_top_n]
        for index, record in enumerate(top):
            for offset, match in enumerate(re.finditer(r'[^。！？.!?]+[。！？.!?]?', record['text'])):
                text = match.group().strip()
                if text:
                    key = f'{index}-{offset}'
                    originals[key] = (record['id'], text)
                    candidates.append({'id': key, 'text': text, 'subquery_ids': record['subquery_ids']})
        try:
            result = await self.model(prompts.REFINE, {'queries': self.queries, 'sentences': candidates})
            selected = result['selected']
            if not isinstance(selected, list) or any(key not in originals for key in selected):
                raise ValueError('invalid_sentence_ids')
            retained = {}
            for key in selected:
                identity, text = originals[key]
                retained.setdefault(identity, []).append(text)
            top_ids = {record['id'] for record in top}
            self.records = [record for record in self.records if record['id'] not in top_ids or record['id'] in retained]
            self.strips.update(retained)
        except Exception:
            self.notices.append('refine_failed')

    async def judge(self):
        if self.complexity == 'simple' and all(any(query['id'] in record['subquery_ids'] for record in self.records) for query in self.queries):
            return False
        try:
            result = await self.model(prompts.JUDGE, {'queries': self.queries, 'evidence': [
                {'text': record['text'], 'subquery_ids': record['subquery_ids']} for record in self.records]})
            ids = {query['id'] for query in self.queries}
            self.insufficient = [key for key in result.get('insufficient', []) if key in ids]
            self.supplement_queries = [text for text in result.get('queries', [])[:2] if isinstance(text, str) and 0 < len(text) <= 4000]
        except Exception:
            self.notices.append('judge_failed')

    async def supplement(self):
        if not self.insufficient or not self.supplement_queries or self.supplemented or not self.settings.retrieval_max_supplement_rounds:
            return False
        if self.request.deadline - time.monotonic() < self.settings.retrieval_stage_timeout_seconds * 2:
            self.notices.append('supplement_skipped_deadline')
            return False
        self.supplemented = True
        previous, original_queries = list(self.records), self.queries
        self.queries = [{'id': self.insufficient[min(index,len(self.insufficient)-1)], 'text': text, 'hyde_used': False}
            for index,text in enumerate(self.supplement_queries)]
        for name in ('search', 'fuse', 'rerank', 'refine'):
            await self.node(name)({})
        merged = {record['id']: record for record in previous}
        merged.update({record['id']: record for record in self.records})
        self.records, self.queries = list(merged.values()), original_queries
        await self.judge()

    async def expand(self):
        async with self.deps.session_factory() as db:
            self.records = await retrieval.expand(db, self.records, self.request.kb_ids, self.settings)

    async def pack(self):
        history = []
        for question, answer in self.request.history:
            history.extend([HumanMessage(content=question), AIMessage(content=answer)])
        self.records, _, skipped = retrieval.budget(self.records, history, self.question, self.settings)
        if skipped:
            self.notices.append('evidence_budget_limited')
        async with self.deps.session_factory() as db:
            if db.bind.dialect.name == 'postgresql':
                await db.connection(execution_options={'isolation_level': 'REPEATABLE READ'})
            frozen = await retrieval.freeze(db, self.records, self.request.kb_ids, self.settings)
        by_id = {reference['index_id']: reference for reference in frozen}
        self.records = [record for record in self.records if record['id'] in by_id]
        items = []
        for index,record in enumerate(self.records):
            reference = by_id.get(record['id'])
            if reference is None:
                continue
            items.append({**record, 'key': f'K{index+1}', 'document_title': record['document_name'],
                'locator': reference.get('source_locations', []), 'strips': self.strips.get(record['id'], []),
                'subquery_ids': record.get('subquery_ids', [])})
        return {'pack': EvidencePack(standalone_question=self.question,
            subqueries=[{key:value for key,value in query.items() if key in ('id','text','hyde_used')} for query in self.queries],
            items=items, insufficient=self.insufficient, notices=list(dict.fromkeys(self.notices)), trace=self.trace, records=self.records)}


async def run_retrieval(request, *, mode, deps):
    if mode not in ('answer', 'evidence'):
        raise ValueError('invalid_retrieval_mode')
    nodes = RetrievalNodes(request, deps)
    if request.defer_refine and mode != 'answer':
        raise ValueError('refine_requires_answer_review')
    graph = StateGraph(State)
    names = ('analyze','hyde','search','fuse','rerank','refine','judge','supplement','expand','pack')
    for name in names:
        graph.add_node(name, nodes.node(name))
    graph.add_edge(START, names[0])
    for first, second in zip(names, names[1:]):
        graph.add_edge(first, second)
    graph.add_edge(names[-1], END)
    result = await asyncio.wait_for(graph.compile().ainvoke({}), max(.01, request.deadline-time.monotonic()))
    pack = result['pack']
    pack.trace = nodes.trace
    return pack
