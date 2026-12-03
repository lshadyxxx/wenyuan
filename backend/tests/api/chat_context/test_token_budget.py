"""QA HTTP + leased execution tests for Chat budget admission."""
import asyncio
from unittest.mock import Mock
from api.chat_context.context_support import submit
from support.qa import FakeModels, execute
from support.chat_counting import CountedProvider


def test_foundation_greeting_without_verified_counter_never_generates(world):
    world[4].qa_routing_policy = 'foundation_v1'
    rid, _ = submit(world, question='你好')
    model = FakeModels()
    model.count_input = None
    asyncio.run(execute(world, rid, model, Mock()))
    result = world[0].get('/api/v1/runs/' + rid).json()
    assert result['run_state'] == 'failed', result
    assert result['error']['code'] == 'chat_token_count_unverified'
    assert model.generated == 0
    assert result['diagnostics']['chat_budget']['status'] == 'blocked'


def test_answer_budget_is_committed_for_the_exact_frozen_messages_before_stream(world):
    from support.qa_models import AuditedModel
    world[4].qa_routing_policy = 'foundation_v1'
    rid, _ = submit(world, question='你好')
    class Counted(AuditedModel, CountedProvider):
        count_input = CountedProvider.count_input
        async def stream(self, messages, *, max_output_tokens=None):
            assert max_output_tokens == 2048
            result = world[0].get('/api/v1/runs/' + rid).json()
            budget = result['turn_context']['coverage']['chat_budget']
            assert budget['status'] == 'ready' and budget['count'] == 100
            assert budget['input_hash'] == result['turn_context']['coverage']['prompt_messages_sha256']
            async for part in super().stream(messages):
                yield part
    model = Counted(world, rid, output='你好！')
    CountedProvider.__init__(model, world[4])
    asyncio.run(execute(world, rid, model, Mock()))
    result = world[0].get('/api/v1/runs/' + rid).json()
    assert result['run_state'] == 'succeeded', result
    assert len(model.inputs) == 1 and model.generated == 1


def test_answer_exact_count_overflow_does_not_send_a_stream_request(world):
    world[4].qa_routing_policy = 'foundation_v1'
    rid, _ = submit(world, question='你好')
    class Overflow(FakeModels, CountedProvider):
        count_input = CountedProvider.count_input
    model = Overflow()
    CountedProvider.__init__(model, world[4], world[4].qa_model_context_tokens)
    asyncio.run(execute(world, rid, model, Mock()))
    result = world[0].get('/api/v1/runs/' + rid).json()
    assert result['run_state'] == 'failed' and result['error']['code'] == 'chat_context_budget_exceeded'
    assert model.generated == 0 and not result['source_references']


def test_model_configuration_changed_during_counting_cannot_generate(world):
    world[4].qa_routing_policy = 'foundation_v1'
    rid, _ = submit(world, question='你好')
    class Changed(FakeModels, CountedProvider):
        async def count_input(self, messages):
            report = await CountedProvider.count_input(self, messages)
            world[4].qa_output_max_tokens += 1
            return report
    model = Changed()
    CountedProvider.__init__(model, world[4])
    asyncio.run(execute(world, rid, model, Mock()))
    result = world[0].get('/api/v1/runs/' + rid).json()
    assert result['run_state'] == 'failed', result
    assert result['error']['code'] == 'qa_configuration_changed'
    assert model.generated == 0 and result['turn_context']['state'] == 'pending'


def test_evidence_invalidated_during_counting_is_not_frozen_or_sent(world, tmp_path):
    import json
    from uuid import UUID
    from sqlalchemy.orm import Session
    from app.modules.chunks.models import ChunkRevision
    from qa_routing.planning_fixtures import concept
    from support.qa import ready
    _, _, store, search = ready(world, tmp_path)
    world[4].qa_routing_policy = 'foundation_v1'
    rid, _ = submit(world, question='ACOS 是什么？', kbs=[world[3]])
    class Changed(FakeModels, CountedProvider):
        async def invoke(self, messages, **kwargs):
            return json.dumps(concept())

        async def count_input(self, messages):
            report = await CountedProvider.count_input(self, messages)
            if 'input' in json.loads(messages[-1]['content']):
                with Session(world[2]) as db, db.begin():
                    revision = db.get(ChunkRevision, UUID(next(iter(store.rows.values()))['revision_id']))
                    revision.content = '已经改变的证据'
            return report
    model = Changed()
    CountedProvider.__init__(model, world[4])
    asyncio.run(execute(world, rid, model, search))
    result = world[0].get('/api/v1/runs/' + rid).json()
    assert model.generated == 0 and not result['source_references']
    assert (result['error'].get('code') == 'evidence_changed' or result['result_context']['task_results'][0]['outcome'] == 'needs_source'), result


def test_answer_counting_wait_has_no_checked_out_database_connection(world):
    world[4].qa_routing_policy = 'foundation_v1'
    rid, _ = submit(world, question='你好')
    class Released(FakeModels, CountedProvider):
        async def count_input(self, messages):
            pool = world[0].app.state.session_factory.kw['bind'].sync_engine.pool
            assert pool.checkedout() == 0
            return await CountedProvider.count_input(self, messages)
    model = Released()
    CountedProvider.__init__(model, world[4])
    asyncio.run(execute(world, rid, model, Mock()))
    result = world[0].get('/api/v1/runs/' + rid).json()
    assert result['run_state'] == 'succeeded', result
    assert len(model.inputs) == 1 and model.generated == 1


def test_bound_attachment_expired_while_counting_cannot_be_sent(world):
    import json
    from datetime import timedelta
    from uuid import UUID
    from sqlalchemy.orm import Session
    from app.modules.attachments.models import Attachment
    from app.modules.qa.service import now
    from api.chat_context.context_support import uploaded
    from support.qa_models import PlannedSectionModel
    source = '## 第2章 规则' + chr(10) + '退货规则' + chr(10) + '## 第4章 物流' + chr(10) + '物流流程'
    sid, items = uploaded(world, files=[('sections.md', source.encode())])
    world[4].qa_routing_policy = 'foundation_v1'
    rid, _ = submit(world, sid=sid, attachments=items, question='总结第2章和第4章')
    class Expired(PlannedSectionModel, CountedProvider):
        async def count_input(self, messages):
            report = await CountedProvider.count_input(self, messages)
            if 'input' in json.loads(messages[-1]['content']):
                with Session(world[2]) as db, db.begin():
                    db.get(Attachment, UUID(items[0]['id'])).expires_at = now() - timedelta(seconds=1)
            return report
    model = Expired(world, rid)
    CountedProvider.__init__(model, world[4])
    asyncio.run(execute(world, rid, model, Mock()))
    result = world[0].get('/api/v1/runs/' + rid).json()
    assert result['run_state'] == 'failed' and result['error']['code'] == 'evidence_changed', result
    assert model.generated == 0 and not result['source_references']


def test_attachment_bundle_bytes_changed_during_review_cannot_freeze(world):
    import json
    from api.chat_context.context_support import uploaded
    from support.qa_models import PlannedSectionModel
    source = '## 第2章 规则' + chr(10) + '退货规则' + chr(10) + '## 第4章 物流' + chr(10) + '物流流程'
    sid, items = uploaded(world, files=[('sections.md', source.encode())])
    world[4].qa_routing_policy = 'foundation_v1'
    rid, _ = submit(world, sid=sid, attachments=items, question='总结第2章和第4章')
    class Changed(PlannedSectionModel):
        async def invoke(self, messages, **kwargs):
            result = await super().invoke(messages, **kwargs)
            if 'input' in json.loads(messages[-1]['content']):
                from app.modules.attachments.models import AttachmentArtifact
                from sqlalchemy.orm import Session
                with Session(world[2]) as db:
                    key = db.query(AttachmentArtifact).filter_by(name='__context.json').one().object_key
                bundle = json.loads(world[1].objects[key]); bundle['text'] += ' unauthorized artifact change'
                world[1].objects[key] = json.dumps(bundle).encode()
            return result
    model = Changed(world, rid)
    asyncio.run(execute(world, rid, model, Mock()))
    result = world[0].get('/api/v1/runs/' + rid).json()
    assert result['run_state'] == 'failed' and result['error']['code'] == 'evidence_changed', result
    assert result['turn_context']['state'] == 'pending' and model.generated == 0
