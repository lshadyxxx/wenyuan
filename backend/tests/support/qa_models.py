"""Controlled planning/answer ports with committed-input auditing."""
import json
from uuid import UUID
from unittest.mock import Mock
from sqlalchemy.orm import Session
from app.modules.conversations.models import Message
from app.modules.qa import turn_context
from support.qa import FakeModels


async def execute_planned(world, rid, models, search):
    from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker
    from app.modules.qa.executor import Execution, Executor
    engine = create_async_engine(world[4].database_url)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    models.settings, models.factory = world[4], factory
    try:
        executor = Executor(factory, world[4])
        claim = await executor.claim()
        assert claim and claim[0] == UUID(rid)
        await Execution(factory, world[4], claim[0], executor.owner, claim[1], models=models, search=search).run()
    finally:
        await engine.dispose()


def bound_review(messages):
    """Fixture quotes bind bytes; this is intentionally not semantic authority."""
    data = json.loads(messages[-1]['content'])
    evidence = {item['evidence_key']: item['reference'] for item in data['input']['evidence']}
    return json.dumps(dict(version=1, manifest_sha256=data['manifest_sha256'], tasks=[dict(
        task_id=task['task_id'], supported_claims=[dict(text='Fixture binding only', citations=[dict(
            evidence_key=key, quote=evidence[key]['actual_text'][:100], start=0,
            end=len(evidence[key]['actual_text'][:100]))]) for key in task['evidence_keys']],
        condition_updates=[], unresolved=[], conflicts=[], needs_supplement=[]) for task in data['input']['tasks']]))


def reviewed_references(world, rid):
    """Return full audit references, not the slim model review projection."""
    with Session(world[2]) as db:
        message = db.get(Message, UUID(rid))
        reviewed = [ref for ref in (message.turn_context or {}).get('skipped', [])
            if ref.get('reason') == 'generation_not_authorized']
        if reviewed:
            return reviewed
        if message.source_references:
            return list(message.source_references)
        saved = message.planning_context['evidence_review']
        payload = json.loads(saved['calls'][-1]['input_messages'][-1]['content'])['input']
        return [item['reference'] for item in payload['evidence']]


class AuditedModel(FakeModels):
    def __init__(self, world, rid, *, forbid_retrieval=False, output='Source supports this.[1]'):
        super().__init__()
        self.world, self.rid, self.output = world, rid, output
        if forbid_retrieval:
            for name in ('embed','rerank','rewrite','invoke'):
                setattr(self, name, Mock(side_effect=AssertionError('attachment/plain called '+name)))

    async def stream(self, messages, *, max_output_tokens=None):
        # Open independent SQL transaction during invocation: freeze was committed.
        with Session(self.world[2]) as db:
            saved = db.get(Message, UUID(self.rid)).turn_context
            assert saved['state']=='frozen' and saved['frozen_at']
            assert saved['prompt_messages']==turn_context.logical_messages(messages)
            assert saved['coverage']['prompt_messages_sha256']==turn_context.messages_hash(saved['prompt_messages'])
            assert saved['cited_ref_nos']==[]
        async for value in super().stream(messages, max_output_tokens=max_output_tokens):
            yield value


class PlannedSectionModel(AuditedModel):
    """Provider port returns a controlled proposal; routing and evidence stay real."""
    def __init__(self, *args, sections=None, input_refs=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.sections = sections or ['第2章', '第4章']
        self.input_refs = input_refs or ['att_1']
        for name in ('embed', 'rerank', 'rewrite'):
            setattr(self, name, Mock(side_effect=AssertionError('input processing must skip retrieval')))

    async def invoke(self, messages, *, max_output_tokens=None):
        if 'input' in json.loads(messages[-1]['content']):
            return bound_review(messages)
        facts = json.loads(messages[-1]['content'])['facts']
        question = facts['original_question']
        return json.dumps({'version': 1, 'tasks': [{
            'task_id': 't1', 'action': 'summarize', 'domains': ['internal_sop'],
            'target': question, 'standalone_question': question,
            'constraints': [], 'input_refs': self.input_refs, 'depends_on': [], 'conditions': [],
            'evidence': {'basis': 'input_bound', 'allowed_source_refs': self.input_refs,
                'coverage': 'named_sections', 'freshness': 'unspecified',
                'sections': self.sections, 'dimensions': []},
            'required_capabilities': ['text_generation'],
            'output': {'format': 'prose', 'language': 'zh-CN', 'concise': True},
        }]}, ensure_ascii=False)
