"""Real PG/SQLite migrations; no application/provider work."""
import os
from pathlib import Path
import subprocess
import sys
from uuid import UUID, uuid4

import pytest
from sqlalchemy import create_engine, inspect, select, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session

BACKEND = Path(__file__).resolve().parents[2]


def migrate(url, target, *, downgrade=False, ok=True):
    result = subprocess.run([sys.executable, '-m', 'alembic',
        'downgrade' if downgrade else 'upgrade', target], cwd=BACKEND,
        env={**os.environ, 'DATABASE_URL': url}, capture_output=True, text=True, timeout=120)
    assert (result.returncode == 0) == ok, result.stderr
    return result


@pytest.mark.parametrize('dialect', ['sqlite', 'postgresql'])
def test_empty_upgrade_and_downgrade_then_refuse_nonempty_contract(tmp_path, dialect):
    schema = None
    if dialect == 'sqlite':
        url = 'sqlite:///' + (tmp_path/'migration.db').as_posix()
    else:
        if os.environ.get('WENYUAN_TEST_POSTGRES') != '1':
            pytest.skip('requires isolated PostgreSQL')
        url_info = make_url(os.environ['DATABASE_URL'])
        assert url_info.host == '127.0.0.1' and url_info.port == 55444
        admin = create_engine(url_info)
        schema = 'pm_migration_' + uuid4().hex
        with admin.begin() as db:
            db.execute(text(f'CREATE SCHEMA {schema}'))
        url = url_info.update_query_dict({'options': f'-csearch_path={schema}'}).render_as_string(hide_password=False)
    engine = create_engine(url)
    try:
        if dialect == 'sqlite':
            # The preexisting 0001 migration uses PG-only ::uuid SQL. Build
            # the 0022 schema from metadata and remove just the two new columns;
            # this checks 0023, not the unsupported historic SQLite chain.
            from app.db import registry
            from app.db.base import Base
            Base.metadata.create_all(engine)
            with engine.begin() as db:
                db.execute(text('ALTER TABLE memory_jobs DROP COLUMN capture_report'))
                db.execute(text('ALTER TABLE memory_revision_supports DROP COLUMN evidence_map'))
            stamped = subprocess.run([sys.executable, '-m', 'alembic', 'stamp', '0022_skill_tasks'],
                cwd=BACKEND, env={**os.environ,'DATABASE_URL':url},capture_output=True,text=True)
            assert stamped.returncode == 0, stamped.stderr
        else:
            migrate(url, '0022_skill_tasks')
        migrate(url, '0023_memory_full_scope_contract')
        from app.modules.memory.compatibility import check_writers
        with engine.connect() as connection:
            ready = check_writers(connection,[BACKEND],inventory_complete=True)
            assert ready['status']=='compatible_local_capture',ready
            assert check_writers(connection,[BACKEND])['status']=='blocked'
            assert check_writers(connection,[BACKEND],inventory_complete=True,
                                 full_scope=True)['status']=='blocked'
            old = os.environ.get('WENYUAN_OLD_BACKEND')
            if old:
                mixed = check_writers(connection,[BACKEND,old],inventory_complete=True)
                assert mixed['status']=='blocked' and 'old_or_unknown_writer' in mixed['reasons']
        assert 'capture_report' in {r['name'] for r in inspect(engine).get_columns('memory_jobs')}
        migrate(url, '0022_skill_tasks', downgrade=True)
        assert 'capture_report' not in {r['name'] for r in inspect(engine).get_columns('memory_jobs')}
        # A legacy row with NULL remains unknown, never populated by upgrade.
        with engine.begin() as db:
            db.execute(text("INSERT INTO accounts (id,username,password_hash,role,enabled,must_change_password,"
                "created_at,updated_at) VALUES (:id,'old','unused','member',true,false,CURRENT_TIMESTAMP,CURRENT_TIMESTAMP)"),
                {'id': uuid4().hex if dialect == 'sqlite' else str(uuid4())})
        # Seed a real legacy NULL job before upgrading, not after it.
        with engine.begin() as db:
            owner = db.scalar(text('SELECT id FROM accounts LIMIT 1'))
            job_id = uuid4().hex if dialect == 'sqlite' else str(uuid4())
            db.execute(text("INSERT INTO memory_jobs (id,owner_id,kind,status,attempts,available_at,lease_epoch,"
                "explicit,idempotency_key,created_at,updated_at) VALUES (:id,:owner,'capture','queued',0,CURRENT_TIMESTAMP,0,false,'migration-contract',CURRENT_TIMESTAMP,CURRENT_TIMESTAMP)"),
                dict(id=job_id,owner=owner))
        migrate(url, '0023_memory_full_scope_contract')
        with engine.begin() as db:
            assert db.scalar(text('SELECT capture_report FROM memory_jobs')) is None
            db.execute(text('UPDATE memory_jobs SET capture_report = :report'),
                {'report': '{"version":1,"status":"partial"}'})
        failure = migrate(url, '0022_skill_tasks', downgrade=True, ok=False)
        assert 'memory_contract_downgrade_refused' in failure.stderr
        assert 'capture_report' in {r['name'] for r in inspect(engine).get_columns('memory_jobs')}
        with engine.begin() as db:
            db.execute(text('UPDATE memory_jobs SET capture_report = NULL'))
        from app.modules.conversations.models import QASession, Message
        from app.modules.memory.models import (MemoryItem, MemorySource, MemoryRevision,
            MemoryRevisionSupport, MemoryUseManifest)
        from datetime import UTC, datetime
        owner_id = UUID(str(owner))
        with Session(engine) as db, db.begin():
            conversation = QASession(principal_id=owner_id)
            db.add(conversation); db.flush()
            message = Message(session_id=conversation.id,request_id=uuid4(),role='user',content='legacy')
            db.add(message); db.flush()
            message_id = message.id
            source = MemorySource(owner_id=owner_id,message_id=message.id,message_content_hash='0'*64,
                message_created_at=datetime.now(UTC),source_seq=1,consent_generation=1)
            item = MemoryItem(owner_id=owner_id,attribute_key='general.fact',identity_key='migration',
                identity_hash='1'*64)
            db.add_all([source,item]);db.flush()
            revision = MemoryRevision(owner_id=owner_id,item_id=item.id,revision_no=1,value={'text':'legacy'})
            db.add(revision);db.flush()
            db.add(MemoryRevisionSupport(revision_id=revision.id,source_id=source.id,source_seq=1,
                evidence_map={'version':1}))
        failure = migrate(url,'0022_skill_tasks',downgrade=True,ok=False)
        assert "'evidence_map': 1" in failure.stderr
        with engine.begin() as db:
            db.execute(text('UPDATE memory_revision_supports SET evidence_map = NULL'))
        with Session(engine) as db, db.begin():
            db.add(MemoryUseManifest(owner_id=owner_id,run_id=message_id,call_id=uuid4(),
                budget={'schema_version':2}))
        failure = migrate(url,'0022_skill_tasks',downgrade=True,ok=False)
        assert "'v2_manifests': 1" in failure.stderr
        with Session(engine) as db, db.begin():
            for row in db.scalars(select(MemoryUseManifest)):
                row.budget = {}
        migrate(url,'0022_skill_tasks',downgrade=True)
    finally:
        engine.dispose()
        if schema:
            with admin.begin() as db:
                db.execute(text(f'DROP SCHEMA {schema} CASCADE'))
            admin.dispose()


def test_actual_archived_api_reads_new_schema_but_preflight_blocks_old_writer(tmp_path):
    """Old code really runs, only against a disposable current-schema database."""
    old = os.environ.get('WENYUAN_OLD_BACKEND')
    if not old or os.environ.get('WENYUAN_TEST_POSTGRES') != '1':
        pytest.skip('requires archived backend and dedicated PostgreSQL')
    url_info = make_url(os.environ['DATABASE_URL'])
    assert url_info.host == '127.0.0.1' and url_info.port == 55444
    admin = create_engine(url_info)
    schema = 'pm_old_runtime_' + uuid4().hex
    with admin.begin() as db:
        db.execute(text(f'CREATE SCHEMA {schema}'))
    url = url_info.update_query_dict({'options': f'-csearch_path={schema}'}).render_as_string(hide_password=False)
    engine = create_engine(url)
    try:
        migrate(url, 'head')
        from app.modules.memory.compatibility import check_writers
        with engine.connect() as db:
            verdict = check_writers(db, [BACKEND, old], inventory_complete=True)
            assert 'old_or_unknown_writer' in verdict['reasons']
        # Exercise the actual launch adapter. Rejected checks must never reach
        # the child command, independently of any model/service startup.
        marker = tmp_path/'writer-started'
        for mode, expected in [('current', 0), ('mixed', 2), ('unconfirmed', 2), ('full_scope', 2)]:
            marker.unlink(missing_ok=True)
            command = [sys.executable, '-m', 'app.modules.memory.compatibility', '--writers', str(BACKEND)]
            if mode == 'mixed':
                command.append(str(old))
            if mode != 'unconfirmed':
                command.append('--inventory-complete')
            if mode == 'full_scope':
                command.append('--full-scope')
            command += ['--exec', sys.executable, '-c',
                        'from pathlib import Path;import sys;Path(sys.argv[1]).touch()', str(marker)]
            checked = subprocess.run(command, cwd=BACKEND,
                env={**os.environ, 'DATABASE_URL': url},capture_output=True,text=True,timeout=30)
            assert checked.returncode == expected, checked.stderr
            assert marker.exists() == (expected == 0), mode
        script = '''
import asyncio,json,sys
from app.bootstrap import create_app
from app.core.config import Settings
from fastapi.testclient import TestClient
settings=Settings(_env_file=None,database_url=sys.stdin.readline().strip(),
    auth_bootstrap_username='testadmin',auth_bootstrap_password='test-initial-password-only',
    outbox_dispatch_enabled=False,qa_executor_enabled=False,indexing_enabled=False,
    redis_url='redis://127.0.0.1:1/0')
app=create_app(settings)
with TestClient(app,backend_options={'loop_factory':asyncio.SelectorEventLoop}) as client:
    login=client.post('/api/v1/auth/login',json={'username':'testadmin','password':'test-initial-password-only'})
    assert login.status_code==200,login.status_code
    client.headers['X-CSRF-Token']=login.json()['csrf_token']
    changed=client.post('/api/v1/auth/password',json={'current_password':'test-initial-password-only','password':'test-changed-password-only'})
    assert changed.status_code==200,changed.status_code
    client.headers['X-CSRF-Token']=changed.json()['csrf_token']
    statuses={route:client.get(route).status_code for route in ['/api/v1/memory/settings','/api/v1/memory/items','/api/v1/sessions']}
    assert all(code==200 for code in statuses.values()),statuses
    print(json.dumps({'old_api_statuses':statuses,'model_calls':0,'scope':'isolated_empty_current_schema'}))
'''
        result = subprocess.run([sys.executable, '-c', script], input=url+'\n',
            cwd=old, env={**os.environ, 'PYTHONPATH': str(old)},
            capture_output=True, text=True, timeout=60)
        if os.environ.get('WENYUAN_LIVE_EVIDENCE_DIR'):
            from pathlib import Path
            directory = Path(os.environ['WENYUAN_LIVE_EVIDENCE_DIR'])
            directory.mkdir(parents=True, exist_ok=True)
            (directory/'old-api-runtime.json').write_text(result.stdout, encoding='utf-8')
        assert result.returncode == 0, result.stderr[-3000:]
    finally:
        engine.dispose()
        with admin.begin() as db:
            db.execute(text(f'DROP SCHEMA {schema} CASCADE'))
        admin.dispose()
