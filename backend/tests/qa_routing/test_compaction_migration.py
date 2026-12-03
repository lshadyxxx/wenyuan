"""Conversation summaries migration in a disposable PostgreSQL schema."""
from datetime import UTC, datetime
import os
from pathlib import Path
import subprocess
import sys
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.engine import make_url

from app.core.config import Settings


def test_compaction_upgrade_and_populated_downgrade_guard():
    if os.environ.get('WENYUAN_TEST_POSTGRES') != '1':
        pytest.skip('requires explicitly enabled disposable PostgreSQL schema')
    base = Settings()
    schema = 'qa_compaction_' + uuid4().hex
    admin = create_engine(base.database_url)
    scoped = make_url(base.database_url).update_query_dict({'options': '-csearch_path=' + schema})
    engine = create_engine(scoped)
    root = Path(__file__).resolve().parents[3]
    env = {**os.environ, 'DATABASE_URL': scoped.render_as_string(hide_password=False),
        'PYTHONPATH': str(root / 'backend')}

    def migrate(direction, revision, expected=0):
        result = subprocess.run([sys.executable, '-m', 'alembic', '-c', 'backend/alembic.ini',
            direction, revision], cwd=root, env=env, capture_output=True, text=True, timeout=60)
        assert (result.returncode == 0) == (expected == 0), 'isolated Alembic operation failed'
        return result

    try:
        with admin.begin() as conn:
            conn.execute(text('CREATE SCHEMA ' + schema))
        migrate('upgrade', '0017_conversation_summaries')
        with engine.connect() as conn:
            names = set(inspect(conn).get_table_names())
            assert 'conversation_summaries' in names
            columns = {column['name'] for column in inspect(conn).get_columns('conversation_summaries')}
            assert {'session_id', 'status', 'generation', 'origin_user_id', 'origin_answer_id',
                'covered_rounds', 'covered_hash', 'covered_count', 'summary',
                'prompt_version', 'model_name', 'estimated_input_bytes', 'created_at'} <= columns
        stamp = datetime(2026, 11, 2, tzinfo=UTC)
        with engine.begin() as conn:
            sid = uuid4()
            conn.execute(text('INSERT INTO sessions (id, workspace_id, title, description, channel, '
                'last_request_state, created_at, updated_at) VALUES (:id, :ws, :title, :description, '
                ':channel, CAST(:state AS jsonb), :stamp, :stamp)'),
                dict(id=sid, ws=uuid4(), title='压缩迁移', description='', channel='web',
                    state='{}', stamp=stamp))
            conn.execute(text('INSERT INTO conversation_summaries (id, session_id, status, generation, '
                'origin_user_id, origin_answer_id, covered_rounds, covered_hash, covered_count, summary, '
                'prompt_version, model_name, estimated_input_bytes, created_at) VALUES '
                '(:id, :sid, :status, :gen, :user, :answer, CAST(:rounds AS jsonb), :hash, :count, :summary, '
                ':version, :model, :size, :stamp)'),
                dict(id=uuid4(), sid=sid, status='active', gen=1, user=uuid4(), answer=uuid4(),
                    rounds='[]', hash='0' * 64, count=0, summary='摘要',
                    version='conversation_summary_v1', model='test', size=10, stamp=stamp))
        result = migrate('downgrade', '0016_capability_registry', expected=1)
        assert 'Conversation summaries exist' in result.stderr
        with engine.begin() as conn:
            conn.execute(text('DELETE FROM conversation_summaries'))
        migrate('downgrade', '0016_capability_registry')
        with engine.connect() as conn:
            assert 'conversation_summaries' not in set(inspect(conn).get_table_names())
    finally:
        with admin.begin() as conn:
            conn.execute(text('DROP SCHEMA IF EXISTS ' + schema + ' CASCADE'))
        engine.dispose()
        admin.dispose()
