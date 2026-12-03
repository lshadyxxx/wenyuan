"""A0 migration tests only create/drop uniquely named disposable PostgreSQL databases."""
import os,subprocess,sys
from pathlib import Path
from datetime import UTC,datetime
from uuid import uuid4
import pytest
from sqlalchemy import create_engine,inspect,text
from sqlalchemy.engine import make_url
BACKEND=Path(__file__).resolve().parents[2]

@pytest.fixture
def database():
    url=os.environ.get('PF2_MIGRATION_TEST_URL')
    if not url:pytest.skip('PF2_MIGRATION_TEST_URL required for isolated PostgreSQL migrations')
    admin=create_engine(url,isolation_level='AUTOCOMMIT');name='chat35_a0_'+uuid4().hex
    with admin.connect() as conn:conn.execute(text(f'CREATE DATABASE "{name}"'))
    target=make_url(url).set(database=name).render_as_string(hide_password=False);engine=create_engine(target)
    try:yield target,engine
    finally:
        engine.dispose()
        with admin.connect() as conn:conn.execute(text(f'DROP DATABASE "{name}" WITH (FORCE)'))
        admin.dispose()

def migrate(url,*args,ok=True):
    proc=subprocess.run([sys.executable,'-m','alembic',*args],cwd=BACKEND,env={**os.environ,'DATABASE_URL':url,'PYTHONPATH':str(BACKEND)},capture_output=True,text=True)
    assert (proc.returncode==0)==ok,proc.stdout+proc.stderr
    return proc

def seed_old(engine):
    sid,mid,rid=uuid4(),uuid4(),uuid4()
    with engine.begin() as conn:
        conn.execute(text("INSERT INTO sessions(id,workspace_id,title,description,channel,last_request_state,created_at,updated_at) VALUES(:s,:w,'old','','web','{}',now(),now())"),dict(s=sid,w=uuid4()))
        conn.execute(text("INSERT INTO messages(id,session_id,request_id,role,attempt_no,content,execution_context,knowledge_references,usage,error,diagnostics,last_seq,lease_epoch,channel,agent_steps,used_memories,mentioned_items,images,attachments,created_at,updated_at) VALUES(:m,:s,:r,'user',1,'old text',CAST(:context AS jsonb),'[]','{}','{}','{}',0,0,'web','[]','[]','[]','[]','[{\"filename\":\"legacy.pdf\"}]',now(),now())"),dict(m=mid,s=sid,r=rid,context='{"version":1,"mode":"knowledge_base"}'))
    return sid,mid

def test_empty_upgrade_downgrade_upgrade(database):
    url,engine=database;migrate(url,'upgrade','head')
    assert {'attachments','attachment_attempts','attachment_artifacts','attachment_generations','attachment_batches'} <= set(inspect(engine).get_table_names())
    checks={v['name'] for v in inspect(engine).get_check_constraints('tasks')};assert 'ck_task_single_source' in checks
    migrate(url,'downgrade','0011_parsing_attempt_sequence')
    assert 'attachments' not in inspect(engine).get_table_names()
    migrate(url,'upgrade','head')

def test_existing_messages_preserved_roundtrip_and_data_guard(database):
    url,engine=database;migrate(url,'upgrade','0011_parsing_attempt_sequence');sid,mid=seed_old(engine)
    migrate(url,'upgrade','head')
    with engine.connect() as conn:
        row=conn.execute(text('SELECT content,execution_context,attachments,turn_context,source_references FROM messages WHERE id=:m'),dict(m=mid)).one()
        assert tuple(row)==('old text',{'version':1,'mode':'knowledge_base'},[{'filename':'legacy.pdf'}],{},[])
    migrate(url,'downgrade','0011_parsing_attempt_sequence');migrate(url,'upgrade','head')
    with engine.connect() as conn:head=conn.scalar(text('SELECT version_num FROM alembic_version'))
    with engine.begin() as conn:conn.execute(text("UPDATE messages SET turn_context=CAST(:context AS jsonb) WHERE id=:m"),dict(m=mid,context='{"version":2}'))
    result=migrate(url,'downgrade','0011_parsing_attempt_sequence',ok=False)
    assert 'Cannot downgrade while attachment or frozen turn context data exists' in result.stderr
    with engine.connect() as conn:assert conn.scalar(text('SELECT version_num FROM alembic_version'))==head
