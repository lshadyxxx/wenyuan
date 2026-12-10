"""Export the full call sequence of one run for offline replay.

Reads span metadata from PostgreSQL and, when content was captured, the request
and response bodies from the private trace bucket. It never calls a model.

    python scripts/trace_replay.py <trace_id> [--output run.json]
"""
import argparse
import json
from pathlib import Path
import sys
from uuid import UUID

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))

from sqlalchemy import create_engine, select  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402

from app.core.config import Settings  # noqa: E402
from app.db import registry  # noqa: E402,F401
from app.modules.tasks.durable import sync_url  # noqa: E402
from app.modules.telemetry.models import TraceSpan  # noqa: E402

FIELDS = ('id', 'trace_id', 'task_id', 'kind', 'operation', 'purpose', 'method', 'request_model',
    'response_model', 'tool_name', 'input_tokens', 'output_tokens', 'started_at', 'duration_ms',
    'first_token_ms', 'status', 'error_code', 'finish_reason', 'dispatch_id', 'background',
    'request_sha256', 'response_sha256', 'content_captured', 'content_ref')


def export(trace_id, settings, store=None):
    engine = create_engine(sync_url(settings.database_url))
    try:
        with Session(engine) as db:
            rows = db.scalars(select(TraceSpan).where(TraceSpan.trace_id == trace_id)
                .order_by(TraceSpan.started_at, TraceSpan.id)).all()
    finally:
        engine.dispose()
    calls = []
    for row in rows:
        call = {name: getattr(row, name) for name in FIELDS}
        call['content'] = None
        if row.content_ref and store is not None:
            call['content'] = json.loads(store.read_from(settings.trace_content_bucket, row.content_ref))
        calls.append(call)
    return dict(trace_id=str(trace_id), calls=calls)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('trace_id', type=UUID)
    parser.add_argument('--output', type=Path)
    args = parser.parse_args(argv)
    settings = Settings()
    from app.integrations.minio import MinioObjectStore
    store = MinioObjectStore(settings)
    try:
        result = export(args.trace_id, settings, store)
    finally:
        store.close()
    text = json.dumps(result, ensure_ascii=False, indent=2, default=str)
    if args.output:
        args.output.write_text(text + '\n', encoding='utf-8')
    else:
        print(text)


if __name__ == '__main__':
    main()
