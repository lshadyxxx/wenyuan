"""Real Alembic history for the fenced checkpointer: upgrade creates the two
checkpoint tables + fence column, and downgrade drops them.  Runs in a disposable
schema only when PG is explicitly enabled (mirrors the planning migration test and
the WENYUAN_TEST_POSTGRES=1 gate)."""
from datetime import UTC, datetime
import json
import os
from pathlib import Path
import subprocess
import sys
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.engine import make_url

from app.core.config import Settings


def test_agent_checkpoint_migration_up_and_downgrade():
    if os.environ.get('WENYUAN_TEST_POSTGRES') != '1':
        pytest.skip('requires explicitly enabled disposable PostgreSQL schema')
    base = Settings()
    schema = 'ag_chk_' + uuid4().hex
    admin = create_engine(base.database_url)
    scoped = make_url(base.database_url).update_query_dict({'options': '-csearch_path=' + schema})
    engine = create_engine(scoped)
    root = Path(__file__).resolve().parents[3]
    env = {**os.environ, 'DATABASE_URL': scoped.render_as_string(hide_password=False),
        'PYTHONPATH': str(root / 'backend')}

    def migrate(direction, revision, expected=0):
        result = subprocess.run(
            [sys.executable, '-m', 'alembic', '-c', 'backend/alembic.ini', direction, revision],
            cwd=root, env=env, capture_output=True, text=True, timeout=120)
        assert (result.returncode == 0) == (expected == 0), 'isolated Alembic operation failed'
        return result

    try:
        with admin.begin() as conn:
            conn.execute(text('CREATE SCHEMA ' + schema))

        migrate('upgrade', '0015_agent_checkpoint_fences')
        with engine.connect() as conn:
            tables = set(inspect(conn).get_table_names())
            assert {'ai_graph_checkpoints', 'ai_graph_writes'} <= tables
            cp_cols = {c['name']: str(c['type']) for c in inspect(conn).get_columns('ai_graph_checkpoints')}
            assert cp_cols['thread_id'].startswith('UUID')
            assert {'checkpoint', 'metadata', '_v1_fence', 'graph_run_id', 'lease_until'} <= cp_cols.keys()
            wr_cols = {c['name'] for c in inspect(conn).get_columns('ai_graph_writes')}
            assert {'thread_id', 'checkpoint_ns', 'checkpoint_id', 'task_id', 'idx',
                    'channel', 'type', 'serialized_value'} <= wr_cols

            # One run row + a checkpoint row to prove the schema accepts the ORM's
            # JSONB shapes and can round-trip through the real DB.
            stamp = datetime(2026, 11, 2, tzinfo=UTC)
            sid, rid, cid4 = str(uuid4()), str(uuid4()), uuid4().hex
            conn.execute(text("""
                INSERT INTO sessions (id, workspace_id, title, description, channel,
                    last_request_state, created_at, updated_at)
                VALUES (:sid, :ws, 'agent', '', 'web', '{}', :t, :t)
            """), {'sid': sid, 'ws': uuid4(), 't': stamp})
            conn.execute(text("""
                INSERT INTO messages (id, session_id, request_id, role, content, run_state,
                    attempt_no, execution_context, turn_context, source_references, knowledge_references,
                    usage, error, diagnostics, last_seq, lease_epoch, channel, agent_steps,
                    used_memories, mentioned_items, images, attachments, created_at, updated_at)
                VALUES (:id, :sid, :req, 'assistant', '', 'running', 1, '{}', '{}', '[]', '[]',
                    '{}', '{}', '{}', 0, 1, 'web', '[]', '[]', '[]', '[]', '[]', :t, :t)
            """), {'id': rid, 'sid': sid, 'req': uuid4(), 't': stamp})
            conn.execute(text("""
                INSERT INTO ai_graph_checkpoints (thread_id, checkpoint_ns, checkpoint_id,
                    parent_checkpoint_id, checkpoint, metadata, graph_run_id, _v1_fence, created_at)
                VALUES (:tid, '', :cid, NULL, CAST(:cp AS jsonb), CAST(:meta AS jsonb), :tid, true, :t)
            """), {'tid': rid, 'cid': cid4,
                'cp': json.dumps({'v': 1, 'id': cid4, 'ts': stamp.isoformat(),
                       'channel_values': {'step': 0}, 'channel_versions': {}, 'versions_seen': {}}),
                'meta': json.dumps({'source': 'input', 'step': -1}), 't': stamp})
            read = conn.execute(text(
                "SELECT checkpoint->'channel_values'->>'step' FROM ai_graph_checkpoints WHERE thread_id=:rid"),
                {'rid': rid}).scalar()
            assert read == '0'

        # Downgrade is a plain drop (my migration has no row guard); it must
        # succeed and remove both tables.
        migrate('downgrade', '0014_qa_planning')
        with engine.connect() as conn:
            assert conn.scalar(text('SELECT version_num FROM alembic_version')) == '0014_qa_planning'
            tables = set(inspect(conn).get_table_names())
            assert not {'ai_graph_checkpoints', 'ai_graph_writes'} & tables

        # Re-upgrade to head to leave the schema consistent for cleanup.
        migrate('upgrade', 'head')
    finally:
        engine.dispose()
        with admin.begin() as conn:
            conn.execute(text('DROP SCHEMA IF EXISTS ' + schema + ' CASCADE'))
        admin.dispose()