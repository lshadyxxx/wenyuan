"""Reference-only, write-fenced agent checkpoints (the future agent-loop seat).

The checkpointer shipped here stores LangGraph control state — references,
step counter, and interrupt/resume hooks — and nothing else.  Content lives in
artifacts / ``turn_context``; a checkpoint never carries plaintext model context.
Writes are fenced by the owning assistant run's lease so a stale or superseded
execution cannot overwrite a successor.  The full agent graph (MCP/skills/tool
loop) is intentionally not implemented here; this is the durable foundation it
will sit on.
"""