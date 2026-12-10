"""Span writers that commit in their own short transaction.

A span write never shares the business transaction and never fails the model
call: any error is logged as a warning and swallowed.
"""
import logging
from uuid import uuid4

from sqlalchemy.orm import Session

from app.modules.telemetry.models import TraceSpan

logger = logging.getLogger(__name__)


def _row(span: dict) -> TraceSpan:
    values = dict(span)
    values.setdefault('id', uuid4())
    return TraceSpan(**values)


class AsyncSpanSink:
    def __init__(self, session_factory, store=None, settings=None):
        self.factory, self.store, self.settings = session_factory, store, settings

    async def write(self, span: dict) -> None:
        try:
            async with self.factory() as db, db.begin():
                db.add(_row(span))
        except Exception as error:
            logger.warning('Trace span write failed error_type=%s', type(error).__name__)


class SyncSpanSink:
    def __init__(self, engine, store=None, settings=None):
        self.engine, self.store, self.settings = engine, store, settings

    def write(self, span: dict) -> None:
        try:
            with Session(self.engine) as db, db.begin():
                db.add(_row(span))
        except Exception as error:
            logger.warning('Trace span write failed error_type=%s', type(error).__name__)


_stores = {}


def content_store(settings):
    """Process-wide trace content store, created only when full content capture is on."""
    if not getattr(settings, 'trace_capture_content', False):
        return None
    key = (settings.minio_endpoint, settings.minio_access_key_id, settings.trace_content_bucket)
    if key not in _stores:
        from app.integrations.minio import MinioObjectStore
        _stores[key] = MinioObjectStore(settings)
    return _stores[key]
