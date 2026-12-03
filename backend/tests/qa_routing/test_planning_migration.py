"""Real Alembic history in a random schema; never touch shared business tables."""
from datetime import UTC, datetime
import os
from pathlib import Path
import subprocess
import sys
from uuid import uuid4
import pytest
from sqlalchemy import create_engine, inspect, text, Table, MetaData, select
from sqlalchemy.engine import make_url
from app.core.config import Settings


def test_planning_upgrade_preserves_old_messages_and_protects_populated_downgrade():
    if os.environ.get('WENYUAN_TEST_POSTGRES') != '1':
        pytest.skip('requires explicitly enabled disposable PostgreSQL schema')
    base = Settings()
    schema = 'qa_p1_migration_' + uuid4().hex
    admin = create_engine(base.database_url)
    scoped = make_url(base.database_url).update_query_dict({'options': '-csearch_path=' + schema})
    engine = create_engine(scoped)
    root = Path(__file__).resolve().parents[3]
    env = {**os.environ, 'DATABASE_URL':scoped.render_as_string(hide_password=False),
        'PYTHONPATH':str(root / 'backend')}
    def migrate(direction, revision, expected=0):
        result = subprocess.run([sys.executable,'-m','alembic','-c','backend/alembic.ini', direction, revision],
            cwd=root, env=env, capture_output=True, text=True, timeout=60)
        assert (result.returncode == 0) == (expected == 0), 'isolated Alembic operation failed'
        return result
    try:
        with admin.begin() as conn:
            conn.execute(text('CREATE SCHEMA ' + schema))
        migrate('upgrade','0013_accounts')
        stamp = datetime(2026,10,29,tzinfo=UTC)
        sid, uid, aid = uuid4(), uuid4(), uuid4()
        with engine.begin() as conn:
            sessions = Table('sessions',MetaData(),autoload_with=conn)
            messages = Table('messages',MetaData(),autoload_with=conn)
            conn.execute(sessions.insert().values(id=sid,workspace_id=uuid4(), title='历史会话',description='',
                channel='web',last_request_state={},created_at=stamp,updated_at=stamp))
            base_row = dict(session_id=sid,request_id=uuid4(),attempt_no=1,execution_context={'version':2,'question':'旧问题'},
                turn_context={},source_references=[],knowledge_references=[],usage={},error={},diagnostics={},last_seq=0,
                lease_epoch=0,channel='web',agent_steps=[],used_memories=[],mentioned_items=[],images=[],attachments=[],
                created_at=stamp,updated_at=stamp)
            conn.execute(messages.insert().values(**base_row,id=uid,role='user',content='旧问题'))
            conn.execute(messages.insert().values(**base_row,id=aid,role='assistant',user_message_id=uid,content='旧回答[1]',run_state='succeeded'))
        migrate('upgrade','0014_qa_planning')
        with engine.connect() as conn:
            rows=conn.execute(text('SELECT content,planning_context,result_context FROM messages ORDER BY role')).all()
            assert rows == [('旧回答[1]',{},{}),('旧问题',{}, {})]
            kinds={c['name']:str(c['type']) for c in inspect(conn).get_columns('messages')}
            assert kinds['planning_context'] == kinds['result_context'] == 'JSONB'
        migrate('downgrade','0013_accounts')
        migrate('upgrade','0014_qa_planning')
        with engine.begin() as conn:
            conn.execute(text("UPDATE messages SET planning_context='{}'::jsonb || jsonb_build_object('version',1) WHERE id=:id"), {'id':aid})
        result=migrate('downgrade','0013_accounts',expected=1)
        assert 'QA planning records exist' in result.stderr
        with engine.connect() as conn:
            assert conn.scalar(text('SELECT version_num FROM alembic_version')) == '0014_qa_planning'
            assert conn.scalar(text('SELECT planning_context FROM messages WHERE id=:id'),{'id':aid}) == {'version':1}
    finally:
        engine.dispose()
        with admin.begin() as conn:
            conn.execute(text('DROP SCHEMA IF EXISTS '+schema+' CASCADE'))
        admin.dispose()
