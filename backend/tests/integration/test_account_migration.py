"""Real Alembic/bootstrap/recovery against disposable PostgreSQL schemas."""
import asyncio
import json
import os
from pathlib import Path
import subprocess
import sys
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, inspect, select, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.identity import SHARED_WORKSPACE_ID
from app.main import create_app
from app.modules.accounts.models import Account
from app.modules.attachments.models import Attachment, AttachmentBatch
from app.modules.conversations.models import QASession, Message
from support.accounts import BOOTSTRAP_PASSWORD, PASSWORD, login_admin

BACKEND = Path(__file__).resolve().parents[2]


@pytest.fixture
def database():
    if os.environ.get('WENYUAN_TEST_POSTGRES') != '1':
        pytest.skip('Set WENYUAN_TEST_POSTGRES=1 for isolated PostgreSQL migrations')
    base = Settings()
    admin = create_engine(base.database_url)
    schema = 'account_migration_' + uuid4().hex
    with admin.begin() as conn:
        conn.execute(text(f'CREATE SCHEMA {schema}'))
    url = make_url(base.database_url).update_query_dict({'options': f'-csearch_path={schema}'}).render_as_string(hide_password=False)
    engine = create_engine(url)
    try:
        yield url, engine
    finally:
        engine.dispose()
        with admin.begin() as conn:
            conn.execute(text(f'DROP SCHEMA {schema} CASCADE'))
        admin.dispose()


def migrate(url, *args, ok=True):
    result = subprocess.run([sys.executable, '-m', 'alembic', *args], cwd=BACKEND,
        env={**os.environ, 'DATABASE_URL': url}, capture_output=True, text=True, timeout=60)
    assert (result.returncode == 0) == ok, result.stderr
    return result


def settings_for(url, **overrides):
    return Settings(_env_file=None, database_url=url, redis_url='redis://127.0.0.1:1/0',
        outbox_dispatch_enabled=False, qa_executor_enabled=False, indexing_enabled=False,
        attachment_enabled=True, **overrides)


def test_empty_schema_roundtrip_and_bootstrap_requires_configuration(database):
    url, engine = database
    migrate(url, 'upgrade', 'head')
    assert {'accounts', 'login_sessions', 'login_throttles'} <= set(inspect(engine).get_table_names())
    assert 'ix_sessions_principal_updated' in {row['name'] for row in inspect(engine).get_indexes('sessions')}
    migrate(url, 'downgrade', '0012_chat_attachments')
    migrate(url, 'upgrade', 'head')
    with pytest.raises(RuntimeError, match='AUTH_BOOTSTRAP'):
        with TestClient(create_app(settings_for(url, auth_bootstrap_username='', auth_bootstrap_password='')),
                backend_options={'loop_factory':asyncio.SelectorEventLoop}):
            pass


def test_legacy_ownership_frozen_context_idempotence_and_local_recovery(database, tmp_path):
    from datetime import UTC, datetime, timedelta
    url, engine = database
    migrate(url, 'upgrade', '0012_chat_attachments')
    sid, aid = uuid4(), uuid4()
    frozen = {'principal_id': None, 'proof': 'original-byte-semantics'}
    with Session(engine) as db, db.begin():
        # Seed through raw SQL: this fixture intentionally starts at 0012,
        # while the current ORM also carries columns added by later revisions
        # (messages.planning_context, sessions.memory_topic_id).
        db.execute(text(
            "INSERT INTO sessions (id, workspace_id, title, description, channel, "
            "last_request_state, created_at, updated_at) VALUES "
            "(:id, :workspace_id, 'legacy', '', 'web', '{}', now(), now())"),
            dict(id=sid, workspace_id=SHARED_WORKSPACE_ID))
        # Seed through raw SQL: the ORM carries columns (planning_context) added
        # after 0012, while this fixture intentionally starts at that revision.
        db.execute(text("INSERT INTO messages (id, session_id, request_id, role, attempt_no, content, "
            "run_state, execution_context, knowledge_references, usage, error, diagnostics, last_seq, "
            "lease_epoch, channel, agent_steps, used_memories, mentioned_items, images, attachments, "
            "created_at, updated_at) VALUES (:id, :sid, :rid, 'assistant', 1, 'old answer', 'succeeded', "
            "CAST(:context AS jsonb), '[]', '{}', '{}', '{}', 0, 0, 'web', '[]', '[]', '[]', '[]', '[]', "
            "now(), now())"), dict(id=uuid4(), sid=sid, rid=uuid4(), context=json.dumps(frozen)))
        batch = AttachmentBatch(session_id=sid, workspace_id=SHARED_WORKSPACE_ID, request_id=uuid4(), payload_hash='a'*64)
        db.add(batch); db.flush()
        db.add(Attachment(id=aid, session_id=sid, workspace_id=SHARED_WORKSPACE_ID, batch_id=batch.id, client_id=uuid4(),
            filename='old.txt', format='txt', media_type='text/plain', size_bytes=3, source_hash='b'*64,
            bucket='test', object_key='old-original', parser='builtin', expires_at=datetime.now(UTC)+timedelta(days=7)))
    migrate(url, 'upgrade', 'head')
    settings = settings_for(url)
    with TestClient(create_app(settings), backend_options={'loop_factory':asyncio.SelectorEventLoop}) as client:
        admin = login_admin(client)
        assert client.get(f'/api/v1/sessions/{sid}/attachments/{aid}').status_code == 200
        old_cookie = dict(client.cookies)
        with Session(engine) as db:
            session = db.get(QASession, sid)
            assert str(session.principal_id) == admin['id'] and session.memory_subject_id == session.principal_id
            message = db.scalar(select(Message).where(Message.session_id == sid))
            assert message.execution_context == frozen and message.content == 'old answer'
            encoded = db.get(Account, session.principal_id).password_hash
    # Changing deployment credentials after the first boot never replaces the account.
    settings.auth_bootstrap_username = 'different'
    settings.auth_bootstrap_password = 'different-bootstrap-password'
    with TestClient(create_app(settings), backend_options={'loop_factory':asyncio.SelectorEventLoop}) as client:
        client.cookies.update(old_cookie)
        assert client.get('/api/v1/auth/me').json()['account']['id'] == admin['id']
        with Session(engine) as db:
            assert len(db.scalars(select(Account)).all()) == 1
            assert db.scalar(select(Account)).password_hash == encoded
        # The partial unique index enforces the single-admin invariant in the DB.
        with Session(engine) as db:
            db.add(Account(username='secondadmin', role='admin', password_hash=encoded))
            with pytest.raises(IntegrityError):
                db.commit()
        recovered = 'recovery-temporary-password'
        password_file = tmp_path / 'recovery.txt'
        password_file.write_text(recovered, encoding='utf-8')
        result = subprocess.run([sys.executable, '-m', 'app.modules.accounts.cli', 'reset-admin', '--password-file', str(password_file)], cwd=BACKEND,
            env={**os.environ, 'DATABASE_URL':url}, capture_output=True, text=True, timeout=30)
        password_file.unlink()
        assert result.returncode == 0, result.stderr
        assert recovered not in result.stdout + result.stderr
        assert client.get('/api/v1/auth/me').status_code == 401
        response = client.post('/api/v1/auth/login', json={'username':'testadmin','password':recovered})
        assert response.status_code == 200 and response.json()['account']['must_change_password']
        assert client.get('/api/v1/sessions').status_code == 403
    with engine.connect() as conn:
        head = conn.scalar(text('SELECT version_num FROM alembic_version'))
    refused = migrate(url, 'downgrade', '0012_chat_attachments', ok=False)
    assert 'Cannot downgrade after accounts exist' in refused.stderr
    with engine.connect() as conn:
        assert conn.scalar(text('SELECT version_num FROM alembic_version')) == head
