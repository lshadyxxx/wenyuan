"""Capability registry: registered MCP/Skill capabilities and their call audit.

This module records what the agent runtime *may* call (a Skill directory scan, an
MCP tool directory) and an append-only call ledger.  It does not by itself decide
whether a capability runs for a given question — that is the QA planner's
``capabilities`` contract, which continues to report ``capability_gap`` when a
task needs an unregistered or currently-unavailable capability.  Mock execution
returns fixed, labelled test payloads so a result is never mistaken for live ERP
data.
"""