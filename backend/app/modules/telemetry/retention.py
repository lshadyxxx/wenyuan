"""Expire trace content and trace metadata in bounded batches."""
import asyncio
import logging
from datetime import UTC, datetime, timedelta

from sqlalchemy import delete, select, update

from app.modules.telemetry.models import TraceSpan

logger = logging.getLogger(__name__)
BATCH = 500


async def _remove(store, settings, keys):
    removed = []
    for key in keys:
        try:
            await asyncio.to_thread(store.remove_from, settings.trace_content_bucket, key)
            removed.append(key)
        except Exception as error:
            logger.warning('Trace content delete failed error_type=%s', type(error).__name__)
    return removed


async def sweep(factory, settings, store_factory, *, now=None):
    """Delete expired content objects (keeping ``content_captured``), then expired rows.

    ``store_factory`` is called only when an object actually needs deleting, so a
    deployment that never captured content never constructs an object store.
    """
    clock = now or datetime.now(UTC)
    content_cutoff = clock - timedelta(days=settings.trace_content_retention_days)
    metadata_cutoff = clock - timedelta(days=settings.trace_metadata_retention_days)
    async with factory() as db:
        content_rows = (await db.execute(select(TraceSpan.id, TraceSpan.content_ref).where(
            TraceSpan.content_ref.is_not(None), TraceSpan.started_at < content_cutoff)
            .order_by(TraceSpan.started_at).limit(BATCH))).all()
    if content_rows:
        removed = set(await _remove(store_factory(), settings, [row.content_ref for row in content_rows]))
        cleared = [row.id for row in content_rows if row.content_ref in removed]
        if cleared:
            async with factory() as db, db.begin():
                await db.execute(update(TraceSpan).where(TraceSpan.id.in_(cleared)).values(content_ref=None))
    async with factory() as db, db.begin():
        expired = (await db.execute(select(TraceSpan.id, TraceSpan.content_ref).where(
            TraceSpan.started_at < metadata_cutoff).order_by(TraceSpan.started_at).limit(BATCH))).all()
        keys = [row.content_ref for row in expired if row.content_ref]
        if keys:
            await _remove(store_factory(), settings, keys)
        if expired:
            await db.execute(delete(TraceSpan).where(TraceSpan.id.in_([row.id for row in expired])))
    return dict(content_cleared=len(content_rows), metadata_deleted=len(expired))
