"""Trace context carried through ContextVars.

``trace_scope`` holds a mutable ``TraceScope``.  Attributes set after binding
(for example the Skill ``task_id`` known only after ``load_skill``) are seen by
child tasks that already copied the context, because they share the object.

``call_label`` holds ``(purpose, dispatch_id)`` for the next model call.  The
innermost ``span_purpose`` wins and is restored on exit.
"""
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from typing import Any
from uuid import UUID

UNLABELED = 'unlabeled'


@dataclass
class TraceScope:
    trace_id: UUID | None
    account_id: UUID | None
    sink: Any
    task_id: UUID | None = None
    background: bool = False


trace_scope: ContextVar[TraceScope | None] = ContextVar('trace_scope', default=None)
call_label: ContextVar[tuple[str, str | None]] = ContextVar('call_label', default=(UNLABELED, None))

_KEEP = object()


@contextmanager
def bind_trace(scope: TraceScope):
    token = trace_scope.set(scope)
    try:
        yield scope
    finally:
        trace_scope.reset(token)


@contextmanager
def span_purpose(purpose: str, dispatch_id: Any = _KEEP):
    """Label model calls in this block; the outer dispatch id is kept unless given."""
    _, outer_dispatch = call_label.get()
    token = call_label.set((purpose, outer_dispatch if dispatch_id is _KEEP else dispatch_id))
    try:
        yield
    finally:
        call_label.reset(token)


def labeled_stream(purpose: str, start):
    """Start a model stream under ``purpose`` and keep that label on every step.

    ``Models.stream`` reads the label when it is called. A caller-side wrapper that is
    itself an async generator only calls it on the first step, after the label block
    has ended, so the label is also set around each step.
    """
    with span_purpose(purpose):
        iterator = start().__aiter__()
    return _LabeledIterator(purpose, iterator)


class _LabeledIterator:
    def __init__(self, purpose, iterator):
        self._purpose, self._iterator = purpose, iterator

    def __aiter__(self):
        return self

    async def __anext__(self):
        with span_purpose(self._purpose):
            return await self._iterator.__anext__()

    async def aclose(self):
        close = getattr(self._iterator, 'aclose', None)
        if close is not None:
            await close()


def current_scope() -> TraceScope | None:
    return trace_scope.get()


def current_label() -> tuple[str, str | None]:
    return call_label.get()
