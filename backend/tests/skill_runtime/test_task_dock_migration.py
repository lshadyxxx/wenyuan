import importlib.util
import os
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import uuid4

import pytest
import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations


def check(connection):
    metadata = sa.MetaData()
    tasks = sa.Table('skill_tasks', metadata, sa.Column('id', sa.Uuid(), primary_key=True),
        sa.Column('status', sa.String(16)), sa.Column('last_run_id', sa.Uuid()),
        sa.Column('version', sa.Integer()), sa.Column('expires_at', sa.DateTime(timezone=True)),
        sa.Column('runtime', sa.JSON()))
    messages = sa.Table('messages', metadata, sa.Column('id', sa.Uuid(), primary_key=True),
        sa.Column('run_state', sa.String(24)), sa.Column('updated_at', sa.DateTime(timezone=True)))
    sessions = sa.Table('sessions', metadata, sa.Column('id', sa.Uuid(), primary_key=True),
        sa.Column('last_request_state', sa.JSON()))
    interactions = sa.Table('skill_interactions', metadata, sa.Column('task_id', sa.Uuid()),
        sa.Column('status', sa.String(16)), sa.Column('task_version', sa.Integer()),
        sa.Column('expires_at', sa.DateTime(timezone=True)))
    commands = sa.Table('skill_commands', metadata, sa.Column('task_id', sa.Uuid()),
        sa.Column('status', sa.String(16)), sa.Column('result', sa.JSON()))
    metadata.create_all(connection)
    stamp = datetime.now(UTC) - timedelta(minutes=5)
    expiry = stamp + timedelta(hours=24)
    ids = [uuid4() for _ in range(8)]
    run_ids = [uuid4() for _ in ids]
    for index, tid in enumerate(ids):
        connection.execute(messages.insert().values(id=run_ids[index],
            run_state='running' if index == 3 else 'failed' if index == 1 else 'succeeded', updated_at=stamp))
        connection.execute(tasks.insert().values(id=tid, last_run_id=run_ids[index], version=6,
            status={4:'waiting',5:'paused',7:'closed'}.get(index,'ready'), expires_at=expiry,
            runtime={'outcome':'blocked' if index == 1 else 'partial','model_rounds':8}))
    sid = uuid4()
    connection.execute(sessions.insert().values(id=sid,
        last_request_state={'skill_task_id':str(ids[0]),'skill_id':'k','skill_selection_revision':2,'other':'preserved'}))
    connection.execute(interactions.insert().values(task_id=ids[2], status='pending', task_version=6, expires_at=expiry))
    connection.execute(commands.insert().values(task_id=ids[6], status='completed', result={'resume_dispatch':'pending'}))
    path = Path(__file__).resolve().parents[2] / 'migrations/versions/0025_task_dock_terminal.py'
    spec = importlib.util.spec_from_file_location('task_dock_migration', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    with Operations.context(MigrationContext.configure(connection)):
        module.upgrade()
        updated = sa.Table('skill_tasks', sa.MetaData(), autoload_with=connection)
        updated.c.id.type = sa.Uuid()
        rows = {row['id']:row for row in connection.execute(sa.select(updated)).mappings()}
        assert [rows[tid]['status'] for tid in ids] == ['ended','ended','ready','ready','waiting','paused','ready','closed']
        for tid in ids[:2]:
            assert rows[tid]['ended_at'].replace(tzinfo=UTC) == stamp
        assert rows[ids[1]]['runtime'] == {'outcome':'blocked','model_rounds':8}
        assert rows[ids[1]]['version'] == 6 and rows[ids[1]]['expires_at'].replace(tzinfo=UTC) == expiry
        state = connection.scalar(sa.select(sessions.c.last_request_state).where(sessions.c.id == sid))
        assert state == {'other':'preserved','skill_selection_revision':3}
        connection.execute(updated.update().where(updated.c.id == ids[0]).values(dock_hidden_at=stamp))
        with pytest.raises(RuntimeError, match='retained'):
            module.downgrade()


def test_sqlite_legacy_ready_backfill_preserves_history(tmp_path):
    engine = sa.create_engine('sqlite:///' + str(tmp_path/'migration.sqlite'))
    with engine.begin() as connection:
        check(connection)
    engine.dispose()


def test_postgres_legacy_ready_backfill_preserves_history():
    if os.environ.get('WENYUAN_TEST_POSTGRES') != '1':
        pytest.skip('isolated PostgreSQL required')
    from app.core.config import Settings
    engine = sa.create_engine(Settings().database_url)
    schema = 'dock_migration_' + uuid4().hex
    try:
        with engine.begin() as connection:
            connection.execute(sa.text('CREATE SCHEMA ' + schema))
            connection.execute(sa.text('SET LOCAL search_path TO ' + schema))
            check(connection)
    finally:
        with engine.begin() as connection:
            connection.execute(sa.text('DROP SCHEMA IF EXISTS ' + schema + ' CASCADE'))
        engine.dispose()
