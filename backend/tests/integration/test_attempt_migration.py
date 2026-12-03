"""RP-1 migrations only touch temporary, uniquely named PostgreSQL databases."""
import os
from datetime import UTC, datetime
from pathlib import Path
import subprocess
import sys
from uuid import uuid4
import pytest
from sqlalchemy import MetaData, Table, create_engine, inspect, text
from sqlalchemy.engine import make_url

BACKEND = Path(__file__).resolve().parents[2]


@pytest.fixture
def database():
    url = os.environ.get('PF2_MIGRATION_TEST_URL')
    if not url:
        pytest.skip('PF2_MIGRATION_TEST_URL required for isolated PostgreSQL migrations')
    admin = create_engine(url, isolation_level='AUTOCOMMIT')
    name = 'rp1_migration_' + uuid4().hex
    with admin.connect() as connection:
        connection.execute(text(f'CREATE DATABASE "{name}"'))
    test_url = make_url(url).set(database=name).render_as_string(hide_password=False)
    engine = create_engine(test_url)
    try:
        yield test_url, engine
    finally:
        engine.dispose()
        with admin.connect() as connection:
            connection.execute(text(f'DROP DATABASE "{name}" WITH (FORCE)'))
        admin.dispose()


def migrate(url, *args, succeeds=True):
    result = subprocess.run([sys.executable, '-m', 'alembic', *args], cwd=BACKEND,
        env={**os.environ, 'DATABASE_URL':url, 'PYTHONPATH':str(BACKEND)}, capture_output=True, text=True)
    assert (result.returncode == 0) == succeeds, result.stdout + result.stderr
    return result


def test_empty_database_full_upgrade_downgrade_and_upgrade(database):
    url, engine = database
    migrate(url, 'upgrade', 'head')
    assert 'current_parsing_attempt_id' in {c['name'] for c in inspect(engine).get_columns('documents')}
    migrate(url, 'downgrade', '0010_multi_format_parsing')
    assert 'sequence' not in {c['name'] for c in inspect(engine).get_columns('parsing_attempts')}
    assert 'current_parsing_attempt_id' not in {c['name'] for c in inspect(engine).get_columns('documents')}
    migrate(url, 'upgrade', 'head')
    unique = {tuple(c['column_names']) for c in inspect(engine).get_unique_constraints('parsing_attempts')}
    assert ('task_id',) not in unique and ('document_id','sequence') in unique and ('step_id',) in unique


def seed(engine):
    now = datetime.now(UTC)
    kb_id,batch_id,doc_id,task_id,step_id,attempt_id,workspace_id = [uuid4() for _ in range(7)]
    metadata = MetaData()
    tables = {name:Table(name,metadata,autoload_with=engine) for name in ('knowledge_bases','upload_batches','documents','tasks','task_steps','parsing_attempts')}
    snapshot = {'chunking':{'chunk_size':700},'mineru_mode':'vlm','kb_config_version':1}
    with engine.begin() as connection:
        connection.execute(tables['knowledge_bases'].insert().values(id=kb_id,workspace_id=workspace_id,name='RP-1 migration'))
        connection.execute(tables['upload_batches'].insert().values(id=batch_id,workspace_id=workspace_id,knowledge_base_id=kb_id,
            payload_hash='a'*64,mineru_mode='vlm',import_overrides={},config_snapshot=snapshot,config_fingerprint='b'*64,kb_config_version=1,created_at=now))
        connection.execute(tables['documents'].insert().values(id=doc_id,workspace_id=workspace_id,knowledge_base_id=kb_id,batch_id=batch_id,
            filename='original.pdf',media_type='application/pdf',size_bytes=100,sha256='c'*64,page_count=1,created_at=now))
        connection.execute(tables['tasks'].insert().values(id=task_id,document_id=doc_id,status='awaiting_review',stage='drafts_ready',received_files=1,
            config_snapshot=snapshot,config_fingerprint='b'*64,created_at=now,updated_at=now))
        connection.execute(tables['task_steps'].insert().values(id=step_id,task_id=task_id,kind='parse_document',status='completed',lease_epoch=1))
        connection.execute(tables['parsing_attempts'].insert().values(id=attempt_id,task_id=task_id,document_id=doc_id,parser='mineru_cloud',phase='completed',
            config_snapshot=snapshot,config_fingerprint='d'*64,retry_count=0,wait_windows=[],warnings=[],page_states=[],created_at=now,updated_at=now))
    return doc_id,task_id,step_id,attempt_id,snapshot


def test_existing_attempt_backfill_roundtrip_preserves_inputs(database):
    url, engine = database
    migrate(url,'upgrade','0010_multi_format_parsing')
    doc_id,task_id,step_id,attempt_id,snapshot = seed(engine)
    migrate(url,'upgrade','head')
    with engine.connect() as connection:
        row = connection.execute(text('SELECT sequence, step_id, previous_attempt_id, config_snapshot, config_fingerprint FROM parsing_attempts')).one()
        assert tuple(row) == (1,step_id,None,snapshot,'d'*64)
        assert connection.scalar(text('SELECT current_parsing_attempt_id FROM documents')) == attempt_id
    migrate(url,'downgrade','0010_multi_format_parsing')
    with engine.connect() as connection:
        assert connection.scalar(text('SELECT config_snapshot FROM parsing_attempts')) == snapshot
        assert connection.scalar(text('SELECT config_fingerprint FROM parsing_attempts')) == 'd'*64
    assert ('task_id',) in {tuple(c['column_names']) for c in inspect(engine).get_unique_constraints('parsing_attempts')}
    migrate(url,'upgrade','head')


def test_multiple_attempts_refuse_downgrade_atomically(database):
    url, engine = database
    migrate(url,'upgrade','0010_multi_format_parsing')
    doc_id,task_id,step_id,attempt_id,snapshot = seed(engine)
    migrate(url,'upgrade','head')
    with engine.connect() as connection:
        head = connection.scalar(text('SELECT version_num FROM alembic_version'))
    new_id = uuid4()
    with engine.begin() as connection:
        connection.execute(text("INSERT INTO parsing_attempts (id,task_id,document_id,sequence,previous_attempt_id,parser,phase,config_snapshot,config_fingerprint,retry_count,wait_windows,warnings,page_states,created_at,updated_at) "
            "SELECT :id,task_id,document_id,2,id,'builtin','preparing',config_snapshot,config_fingerprint,0,'[]','[]','[]',created_at,updated_at FROM parsing_attempts WHERE id=:old"),{'id':new_id,'old':attempt_id})
        connection.execute(text('UPDATE documents SET current_parsing_attempt_id=:id'),{'id':new_id})
    result = migrate(url,'downgrade','0010_multi_format_parsing',succeeds=False)
    assert 'Cannot downgrade while multiple parsing attempts' in result.stderr
    with engine.connect() as connection:
        assert connection.scalar(text('SELECT version_num FROM alembic_version')) == head
        assert connection.scalar(text('SELECT count(*) FROM parsing_attempts')) == 2
        assert connection.scalar(text('SELECT current_parsing_attempt_id FROM documents')) == new_id


def test_concurrent_reselection_creates_one_attempt(database, monkeypatch):
    import asyncio
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
    from app.core.config import Settings
    from app.core.errors import ApiError
    from app.core.identity import SHARED_WORKSPACE_ID
    from app.modules.ingestion import operations
    from app.modules.ingestion.contracts import ReselectParser
    from app.processing.formats import registry as formats

    url, engine = database
    migrate(url, 'upgrade', '0010_multi_format_parsing')
    doc_id, task_id, step_id, attempt_id, _ = seed(engine)
    migrate(url, 'upgrade', 'head')
    with engine.begin() as connection:
        for table in ('knowledge_bases', 'upload_batches', 'documents'):
            connection.execute(text(f'UPDATE {table} SET workspace_id=:workspace'), {'workspace':SHARED_WORKSPACE_ID})
        connection.execute(text("INSERT INTO source_files (id,document_id,bucket,object_key,created_at) VALUES (:id,:doc,'test','original.pdf',now())"),
            {'id':uuid4(), 'doc':doc_id})
    monkeypatch.setattr(formats, '_verified', dict(formats._verified))
    monkeypatch.setattr(formats, '_checks', dict(formats._checks))
    formats.register_verified('builtin', ('pdf',), availability=lambda settings: None)
    settings = Settings(_env_file=None, database_url=url, outbox_dispatch_enabled=False)
    original = operations.document_row

    async def exercise():
        async_engine = create_async_engine(url)
        factory = async_sessionmaker(async_engine, expire_on_commit=False)
        barrier = asyncio.Barrier(2)

        async def stale_read(session, document_id):
            row = await original(session, document_id)
            if not session.info.get('read_before_lock'):
                session.info['read_before_lock'] = True
                await barrier.wait()
            return row

        monkeypatch.setattr(operations, 'document_row', stale_read)

        async def request():
            async with factory() as session:
                try:
                    result = await operations.reselect(doc_id, ReselectParser(engine='builtin', expected_attempt_id=attempt_id), settings, session)
                    return (200, result.status)
                except ApiError as error:
                    await session.rollback()
                    return (error.status_code, error.code)
        try:
            return await asyncio.wait_for(asyncio.gather(request(), request()), timeout=20)
        finally:
            await async_engine.dispose()

    with asyncio.Runner(loop_factory=asyncio.SelectorEventLoop) as runner:
        responses = runner.run(exercise())
    assert sorted(responses) == [(200,'queued'), (409,'parsing_attempt_changed')]
    with engine.connect() as connection:
        assert connection.scalar(text('SELECT count(*) FROM parsing_attempts')) == 2
        assert connection.scalar(text("SELECT count(*) FROM task_steps WHERE kind LIKE 'parse_attempt:%'")) == 1
        assert connection.scalar(text('SELECT count(*) FROM task_outbox')) == 1
