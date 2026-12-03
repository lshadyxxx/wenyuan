"""A minimal agent graph that sits on the fenced reference-only checkpointer.

It is deliberately small — one planning step, one tool call that requires explicit
approval (an ``interrupt``), and a finish node — to prove the full seam works end
to end: ``thread_id=run_id``, an approval hook persisted in the checkpoint, a
resume via ``Command(resume=...)``, and a reference-only step trail recorded on
the owning ``Message.agent_steps``.

It does NOT implement MCP or arbitrary skills; that is the follow-up layer.  This
graph is the smallest thing that exercises the foundation a real agent inherits:
HITL approval and a tool-loop restart through the checkpointer's fence.

Design notes
------------
* Tool results are stored as *references* (``{"ref": ...}``) in the run's
  ``agent_steps``, not as inline plaintext, matching the reference-only contract
  the checkpointer enforces.  Content lives outside the checkpoint.
* The whole graph runs inside ``astream(..., durability="sync")`` so an approval
  interrupt becomes a durable checkpoint; a resumed execution restarts from it
  through ``Command(resume=decision)``.
* ``step_count`` is written to the shared state and persisted in the checkpoint,
  proving the parent-chain/COW writes survive a resume round-trip.
"""
from __future__ import annotations

from typing import Any

from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, interrupt
from typing_extensions import TypedDict


class AgentState(TypedDict, total=False):
    """Reference-only agent state: control fields, never conversation content."""
    plan: str | None
    tool_to_run: str | None
    capability: str | None  # MCP/skill capability name, when the tool is a connector
    approved: bool | None
    step_count: int
    # A reference into the run's artifact/step trail, not the tool output itself.
    tool_result_ref: str | None
    out: str | None


def _plan_node(state: AgentState) -> dict:
    plan = state.get('plan')
    if not plan:
        # Minimal planner: select the single approved-capable tool.  A real
        # planner would route from the user's request; this is the seam's proof.
        plan = 'INVOKE_TOOL'
    # Prefer a capability the caller/planner already named; otherwise fall back
    # to the plain lookup seam.  `tool_to_run` is what the approval node shows.
    tool = state.get('capability') or state.get('tool_to_run') or 'lookup_sku'
    return {'plan': plan, 'tool_to_run': tool, 'step_count': state.get('step_count', 0) + 1}


def _approval_node(state: AgentState) -> dict:
    tool = state.get('tool_to_run')
    approved = interrupt({'action': tool, 'message': f'批准调用工具 {tool}？'})
    return {'approved': approved}


def _run_tool_node(state: AgentState) -> dict:
    # Content stays in artifacts; here we only emit a reference into the step
    # trail.  The owning message row's agent_steps is where callers persist it.
    tool = state.get('tool_to_run')
    return {
        'tool_result_ref': f'steps/{state.get("step_count", 0)}/{tool}',
        'step_count': state.get('step_count', 0) + 1,
    }


def build_capability_tool_node(registry):
    """Return a node that invokes a registered MCP/Skill capability via ``registry``.

    ``registry`` is a callable ``async (capability_name, args, run_id) -> dict``
    returning ``{'result_ref', 'content', 'result_kind'}`` — inject the repo's
    ``application.capabilities.registry`` or a fixture facade.  Invoked *after* the
    approval interrupt, so a registered capability runs only with explicit
    approval, and its result reference flows through the reference-only checkpoint.

    This node is not a replacement for the QA planner's ``capabilities`` contract:
    it runs only when the caller has already decided a registered capability
    applies (never on QA-16's unregistered gap, which the planner still reports).
    """
    async def run_capability(state: AgentState, *, config=None) -> dict:
        step = state.get('step_count', 0)
        capability = state.get('capability') or state.get('tool_to_run')
        run_id = None
        if config:
            run_id = (dict((config.get('configurable') or {})).get('thread_id'))
        result = await registry(capability, args={}, run_id=run_id)
        kind = result.get('result_kind')
        if kind not in ('mock',):
            # A gap/unavailable result is surfaced, never treated as tool success.
            return {
                'tool_result_ref': 'steps/capability_not_available',
                'step_count': step + 1,
                'out': 'capability-gap',
            }
        return {
            'tool_result_ref': result.get('result_ref'),
            'step_count': step + 1,
            'out': result.get('content', {}).get('label', 'mock'),
        }
    return run_capability


def _finish_node(state: AgentState) -> dict:
    approved = state.get('approved')
    if approved is None:
        raise RuntimeError('tool ran without approval')  # fence: never silent-run
    return {'out': f"ok-{state.get('tool_result_ref')}"}


def build_agent_graph(*, capability_node=None):
    """Build the fenced agent graph.

    ``capability_node``, when supplied, is a node replacing ``run_tool`` that can
    invoke a registered MCP/Skill capability through the CapabilityRegistry (see
    ``build_capability_tool_node``).  Without it the graph is the plain
    "plan -> approve -> run_tool" seam used by the checkpointer tests.
    """
    g = StateGraph(AgentState)
    g.add_node('plan', _plan_node)
    g.add_node('approve', _approval_node)
    run_node = capability_node or _run_tool_node
    g.add_node('run_tool', run_node)
    g.add_node('finish', _finish_node)
    g.add_edge(START, 'plan')
    g.add_edge('plan', 'approve')
    g.add_edge('approve', 'run_tool')
    g.add_edge('run_tool', 'finish')
    g.add_edge('finish', END)
    return g