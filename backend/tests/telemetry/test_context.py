"""Trace scope binding and purpose labels."""
import asyncio
from uuid import uuid4

from app.modules.telemetry.context import (TraceScope, UNLABELED, bind_trace, current_label,
    current_scope, span_purpose)
from app.modules.telemetry.prompts import prompt_id


def test_purpose_nests_and_restores():
    assert current_label() == (UNLABELED, None)
    with span_purpose('skill_act', 'dispatch-1'):
        assert current_label() == ('skill_act', 'dispatch-1')
        with span_purpose('retrieval_hyde'):
            # Inner purpose wins; the outer dispatch id is kept.
            assert current_label() == ('retrieval_hyde', 'dispatch-1')
        assert current_label() == ('skill_act', 'dispatch-1')
        with span_purpose('review', None):
            assert current_label() == ('review', None)
    assert current_label() == (UNLABELED, None)


def test_purpose_restores_after_exception():
    try:
        with span_purpose('plan'):
            raise RuntimeError('boom')
    except RuntimeError:
        pass
    assert current_label() == (UNLABELED, None)


def test_child_task_sees_task_id_set_after_copy():
    async def scenario():
        scope = TraceScope(trace_id=uuid4(), account_id=uuid4(), sink=None)
        seen = []
        started = asyncio.Event()
        proceed = asyncio.Event()

        async def child():
            started.set()
            await proceed.wait()
            seen.append(current_scope().task_id)

        with bind_trace(scope):
            task = asyncio.create_task(child())  # copies the context now
            await started.wait()
            task_id = uuid4()
            scope.task_id = task_id
            proceed.set()
            await task
        assert seen == [task_id]
        assert current_scope() is None

    asyncio.run(scenario())


def test_bind_trace_restores_previous_scope():
    outer = TraceScope(trace_id=uuid4(), account_id=None, sink=None)
    inner = TraceScope(trace_id=uuid4(), account_id=None, sink=None, background=True)
    with bind_trace(outer):
        with bind_trace(inner):
            assert current_scope() is inner
        assert current_scope() is outer
    assert current_scope() is None


def test_prompt_id_changes_with_template_text():
    first = prompt_id('qa_plan', 'template v1')
    assert first.startswith('qa_plan:') and len(first) == len('qa_plan:') + 12
    assert prompt_id('qa_plan', 'template v1') == first
    assert prompt_id('qa_plan', 'template v2') != first
