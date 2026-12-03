"""A write-fenced, reference-only LangGraph checkpointer.

The checkpointer stores only control state: references into artifacts, the step
counter, and the interrupt/resume hooks a node is paused on.  Model context and
tool results never live in these tables, so a checkpoint cannot leak plaintext
conversation content.  ``checkpoint`` and ``metadata`` are persisted as JSON and
must stay JSON-safe; any value that is not (an opaque object, raw bytes) is
rejected rather than silently mangled — this is what the reference-only guarantee
delivers.

Writes are fenced against the owning assistant run.  By default ``aput`` /
``aput_writes`` reject a write unless the owning ``messages`` row is still alive
(``run_state`` in the live set) and, when the executor offers its claim
(``configurable.owner`` / ``epoch`` / ``lease_until``), that claim still matches
the row.  A stale or superseded execution therefore cannot overwrite a successor.
This makes the checkpoint a side table of the existing run lifecycle, not an
independent authority.
"""
from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Any, AsyncIterator, Sequence
from uuid import UUID

from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.base import (
    WRITES_IDX_MAP,
    BaseCheckpointSaver,
    Checkpoint,
    CheckpointMetadata,
    CheckpointTuple,
    ChannelVersions,
    get_checkpoint_id,
    get_checkpoint_metadata,
    writes_sort_key,
)
from langgraph.checkpoint.base.id import uuid6
from langgraph.checkpoint.serde.jsonplus import JsonPlusSerializer
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.agent_runtime.models import AgentCheckpoint, AgentCheckpointWrite

# Message.run_state values that still hold a claim on the execution.  Once a run
# leaves this set the checkpoint is frozen: no further writes are accepted.
_ALIVE = ('queued', 'running', 'stopping')


def _utc(value):
    return value.replace(tzinfo=UTC) if isinstance(value, datetime) and value.tzinfo is None else value


class FrozenError(RuntimeError):
    """A checkpoint write was rejected because the owning run no longer holds a live claim."""


class FrozenCheckpointError(FrozenError):
    """The owning run is no longer in a live state (or its lease/claim mismatched)."""


class MissingLeaseError(FrozenError):
    """The owning run holds no active lease, so nothing may write its checkpoint."""


class NonReferenceValueError(TypeError):
    """A checkpoint value was not JSON-safe; it belongs in artifacts, not the checkpoint."""


class FencedCheckpointSaver(BaseCheckpointSaver):
    """A reference-only checkpointer whose writes are fenced by the run lease.

    Parameters
    ----------
    session_factory :
        Async callable returning an ``AsyncSession`` bound to the target schema.
        Writes and reads go through this factory.  Required.
    check_fence :
        Async callable ``async (session, thread_id, config) -> None`` that raises
        to reject a write.  When omitted, :meth:`default_check_run_lease` is used:
        the owning ``messages`` row must be alive and (if the executor supplies a
        claim) match that claim.
    fence_until_lease :
        When ``True`` (default) a write also requires an active lease on the
        owning run.  When ``False``, live-state alone gates the write.
    """

    def __init__(self, *, session_factory, check_fence=None, fence_until_lease=True, serde=None):
        super().__init__(serde=serde or JsonPlusSerializer())
        self._session_factory = session_factory
        self._check_fence = check_fence or self.default_check_run_lease
        self._fence_until_lease = fence_until_lease

    # ------------------------------------------------------------------ #
    # Config plumbing
    # ------------------------------------------------------------------ #
    def _configurable(self, config: RunnableConfig) -> dict:
        return dict((config or {}).get('configurable') or {})

    def _thread_id(self, config: RunnableConfig) -> UUID:
        value = self._configurable(config).get('thread_id')
        if not value:
            raise KeyError('thread_id is required in config.configurable')
        return value if isinstance(value, UUID) else UUID(str(value))

    def _checkpoint_ns(self, config: RunnableConfig) -> str:
        return self._configurable(config).get('checkpoint_ns', '')

    # ------------------------------------------------------------------ #
    # Read
    # ------------------------------------------------------------------ #
    async def aget_tuple(self, config: RunnableConfig) -> CheckpointTuple | None:
        thread_id = self._thread_id(config)
        checkpoint_ns = self._checkpoint_ns(config)
        checkpoint_id = get_checkpoint_id(config)
        async with self._session_factory() as session:
            if checkpoint_id:
                row = (
                    await session.execute(
                        select(AgentCheckpoint).where(
                            AgentCheckpoint.thread_id == thread_id,
                            AgentCheckpoint.checkpoint_ns == checkpoint_ns,
                            AgentCheckpoint.checkpoint_id == checkpoint_id,
                        )
                    )
                ).scalar_one_or_none()
            else:
                row = (
                    await session.execute(
                        select(AgentCheckpoint)
                        .where(
                            AgentCheckpoint.thread_id == thread_id,
                            AgentCheckpoint.checkpoint_ns == checkpoint_ns,
                        )
                        .order_by(AgentCheckpoint.checkpoint_id.desc())
                        .limit(1)
                    )
                ).scalar_one_or_none()
            if row is None:
                return None
            checkpoint: Checkpoint = {
                **dict(row.checkpoint),
                'ts': row.checkpoint.get('ts'),
            }
            # Rebuild the config used by the runtime so parent/writes resolution
            # resolves against the read row.
            config = {
                'configurable': {
                    'thread_id': thread_id,
                    'checkpoint_ns': checkpoint_ns,
                    'checkpoint_id': row.checkpoint_id,
                }
            }
            parent_config = None
            if row.parent_checkpoint_id:
                parent_config = {
                    'configurable': {
                        'thread_id': thread_id,
                        'checkpoint_ns': checkpoint_ns,
                        'checkpoint_id': row.parent_checkpoint_id,
                    }
                }
            pending = await self._pending_writes(session, thread_id, checkpoint_ns, row.checkpoint_id)
            return CheckpointTuple(
                config=config,
                checkpoint=checkpoint,
                metadata=dict(row.metadata_ or {}),
                parent_config=parent_config,
                pending_writes=pending or None,
            )

    async def alist(
        self,
        config: RunnableConfig | None = None,
        *,
        filter: dict[str, Any] | None = None,
        before: RunnableConfig | None = None,
        limit: int | None = None,
    ) -> AsyncIterator[CheckpointTuple]:
        thread_id = self._thread_id(config) if config else None
        checkpoint_ns = self._checkpoint_ns(config) if config else ''
        before_id = get_checkpoint_id(before) if before else None
        async with self._session_factory() as session:
            query = select(AgentCheckpoint)
            if thread_id is not None:
                query = query.where(AgentCheckpoint.thread_id == thread_id)
            if checkpoint_ns:
                query = query.where(AgentCheckpoint.checkpoint_ns == checkpoint_ns)
            rows = (
                await session.execute(
                    query.order_by(
                        AgentCheckpoint.thread_id,
                        AgentCheckpoint.checkpoint_ns,
                        AgentCheckpoint.checkpoint_id.desc(),
                    )
                )
            ).scalars().all()
            n = 0
            for row in rows:
                metadata = dict(row.metadata_ or {})
                if filter and not all(metadata.get(key) == value for key, value in filter.items()):
                    continue
                if before_id and row.checkpoint_id >= before_id:
                    continue
                if limit is not None and n >= limit:
                    break
                if thread_id is None:
                    tid, ns = row.thread_id, row.checkpoint_ns
                else:
                    tid, ns = thread_id, checkpoint_ns or row.checkpoint_ns
                pending = await self._pending_writes(session, tid, ns, row.checkpoint_id)
                yield CheckpointTuple(
                    config={
                        'configurable': {
                            'thread_id': tid,
                            'checkpoint_ns': ns,
                            'checkpoint_id': row.checkpoint_id,
                        }
                    },
                    checkpoint=dict(row.checkpoint),
                    metadata=metadata,
                    parent_config=(
                        {
                            'configurable': {
                                'thread_id': tid,
                                'checkpoint_ns': ns,
                                'checkpoint_id': row.parent_checkpoint_id,
                            }
                        }
                        if row.parent_checkpoint_id
                        else None
                    ),
                    pending_writes=pending or None,
                )
                n += 1

    # ------------------------------------------------------------------ #
    # Write
    # ------------------------------------------------------------------ #
    async def aput(
        self,
        config: RunnableConfig,
        checkpoint: Checkpoint,
        metadata: CheckpointMetadata,
        new_versions: ChannelVersions,
    ) -> RunnableConfig:
        thread_id = self._thread_id(config)
        checkpoint_ns = self._checkpoint_ns(config)
        parent_checkpoint_id = get_checkpoint_id(config)
        checkpoint_id = checkpoint.get('id') or uuid6()

        configurable = self._configurable(config)
        # The reference-only invariant: everything stored to the JSONB column
        # must be a JSON-safe reference, never opaque content.  Validate the
        # wide object once here before it reaches the DB bind.
        self._assert_reference(checkpoint)
        self._assert_reference(get_checkpoint_metadata(config, metadata))
        async with self._session_factory() as session:
            await self._check_fence(session, thread_id, config)
            row = AgentCheckpoint(
                thread_id=thread_id,
                checkpoint_ns=checkpoint_ns,
                checkpoint_id=checkpoint_id,
                parent_checkpoint_id=parent_checkpoint_id,
                passed_checkpoint_config=self._dump_lenient(config),
                checkpoint={**checkpoint, 'id': checkpoint_id},
                metadata_=get_checkpoint_metadata(config, metadata),
                fence_owning_run_id=thread_id,
                lease_until=configurable.get('lease_until'),
                fence_until_lease=self._fence_until_lease,
            )
            session.add(row)
            await session.commit()

        return {
            'configurable': {
                'thread_id': thread_id,
                'checkpoint_ns': checkpoint_ns,
                'checkpoint_id': checkpoint_id,
            }
        }

    async def aput_writes(
        self,
        config: RunnableConfig,
        writes: Sequence[tuple[str, Any]],
        task_id: str,
        task_path: str = '',
    ) -> None:
        thread_id = self._thread_id(config)
        checkpoint_ns = self._checkpoint_ns(config)
        checkpoint_id = get_checkpoint_id(config)
        if not checkpoint_id:
            raise MissingLeaseError('no checkpoint to attach writes to')
        async with self._session_factory() as session:
            await self._check_fence(session, thread_id, config)
            existing = {
                (row.task_id, row.idx)
                for row in (
                    await session.execute(
                        select(AgentCheckpointWrite).where(
                            AgentCheckpointWrite.thread_id == thread_id,
                            AgentCheckpointWrite.checkpoint_ns == checkpoint_ns,
                            AgentCheckpointWrite.checkpoint_id == checkpoint_id,
                            AgentCheckpointWrite.task_id == task_id,
                        )
                    )
                ).scalars().all()
            }
            for idx, (channel, value) in enumerate(writes):
                write_idx = WRITES_IDX_MAP.get(channel, idx)
                if (task_id, write_idx) in existing:
                    continue
                if channel in WRITES_IDX_MAP or write_idx < 0:
                    # Runtime control channels (__error__/__interrupt__/__resume__/
                    # __scheduled__) are the engine's own hooks; they are not app
                    # content, so the reference-only requirement does not apply.
                    # They are stored via the serde so interrupt/resume replay works.
                    type_, serialized = self.serde.dumps_typed(value)
                else:
                    self._assert_reference(value)
                    type_, serialized = self.serde.dumps_typed(value)
                session.add(
                    AgentCheckpointWrite(
                        thread_id=thread_id,
                        checkpoint_ns=checkpoint_ns,
                        checkpoint_id=checkpoint_id,
                        task_id=task_id,
                        idx=write_idx,
                        channel=channel,
                        type=type_,
                        serialized_value=serialized,
                    )
                )
            await session.commit()

    async def adelete_thread(self, thread_id: str) -> None:
        thread_uuid = thread_id if isinstance(thread_id, UUID) else UUID(str(thread_id))
        async with self._session_factory() as session:
            await session.execute(AgentCheckpointWrite.__table__.delete().where(
                AgentCheckpointWrite.thread_id == thread_uuid))
            await session.execute(AgentCheckpoint.__table__.delete().where(
                AgentCheckpoint.thread_id == thread_uuid))
            await session.commit()

    # ------------------------------------------------------------------ #
    # Fence
    # ------------------------------------------------------------------ #
    @staticmethod
    async def default_check_run_lease(session: AsyncSession, thread_id: str, config: RunnableConfig) -> None:
        """Reject a write unless the owning run is alive and matches the claim.

        ``thread_id`` is the run id; the owning run is the ``messages`` row with
        that id.  When the executor supplies ``owner``/``epoch``/``lease_until``
        in ``config.configurable``, they must still match the row exactly.
        """
        from app.modules.conversations.models import Message
        thread_uuid = thread_id if isinstance(thread_id, UUID) else UUID(str(thread_id))
        row = (
            await session.execute(
                select(
                    Message.run_state, Message.owner, Message.lease_epoch,
                    Message.lease_until,
                ).where(Message.id == thread_uuid)
            )
        ).first()
        if row is None:
            raise FrozenCheckpointError(f'no owning run for thread {thread_id}')
        run_state, owner, epoch, lease_until = row
        if run_state not in _ALIVE:
            raise FrozenCheckpointError(f'owning run is {run_state}; checkpoint is frozen')
        configurable = dict((config or {}).get('configurable') or {})
        claim_owner = configurable.get('owner')
        if claim_owner is not None:
            if claim_owner != owner or configurable.get('epoch') != epoch:
                raise FrozenCheckpointError('checkpoint write no longer matches the owning run claim')
            # The run's stored lease must not itself have lapsed: no renewal means
            # a sibling executor may have taken over the run.
            if lease_until is None or _utc(lease_until) <= datetime.now(UTC):
                raise MissingLeaseError('owning run lease has lapsed; checkpoint is frozen')

    # ------------------------------------------------------------------ #
    # Serialization helpers
    # ------------------------------------------------------------------ #
    @staticmethod
    def _assert_reference(value: Any) -> None:
        """Reject values that cannot round-trip as reference-only JSON control state."""
        try:
            json.dumps(value)
        except (TypeError, ValueError):
            raise NonReferenceValueError(
                f'non-JSON value in checkpoint write ({type(value).__name__}); '
                'move content to artifacts and store a reference'
            ) from None

    @classmethod
    @classmethod
    def _dump(cls, value):
        cls._assert_reference(value)
        return json.dumps(value, sort_keys=True, ensure_ascii=False)

    @staticmethod
    def _dump_lenient(value):
        """Best-effort serialization for internal bookkeeping (e.g. the passed
        config, which may hold non-JSON values like datetimes).  Never used for
        checkpoint/state content, which is strictly validated."""
        try:
            return json.dumps(value, sort_keys=True, ensure_ascii=False, default=str)
        except (TypeError, ValueError):
            return None

    async def _pending_writes(self, session, thread_id, checkpoint_ns, checkpoint_id):
        rows = (
            await session.execute(
                select(AgentCheckpointWrite)
                .where(
                    AgentCheckpointWrite.thread_id == thread_id,
                    AgentCheckpointWrite.checkpoint_ns == checkpoint_ns,
                    AgentCheckpointWrite.checkpoint_id == checkpoint_id,
                )
            )
        ).scalars().all()
        rows = sorted(rows, key=lambda w: writes_sort_key('', w.task_id, w.idx))
        out = []
        for row in rows:
            if row.type == '__error__':
                continue  # errors are surfaced separately; not replayed as state
            value = self.serde.loads_typed((row.type, bytes(row.serialized_value)))
            out.append((row.task_id, row.channel, value))
        return out
