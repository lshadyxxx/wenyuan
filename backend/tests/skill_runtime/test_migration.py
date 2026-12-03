"""Apply the new migration to isolated historical tables with retained data."""
import importlib.util
import os
from pathlib import Path
from uuid import uuid4
import pytest
import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations
from app.core.config import Settings

ROOT = Path(__file__).resolve().parents[3]


def roundtrip(connection):
    metadata = sa.MetaData()
    sa.Table('accounts', metadata, sa.Column('id', sa.Uuid(), primary_key=True))
    sa.Table('knowledge_bases', metadata, sa.Column('id', sa.Uuid(), primary_key=True))
    entries = sa.Table('capability_entries', metadata, sa.Column('id', sa.Uuid(), primary_key=True),
        sa.Column('source', sa.String(16)), sa.Column('name', sa.String(128)),
        sa.Column('mock_payload', sa.String(32)))
    calls = sa.Table('capability_calls', metadata, sa.Column('id', sa.Uuid(), primary_key=True), sa.Column('result_ref', sa.String(512)))
    metadata.create_all(connection)
    eid, cid = uuid4(), uuid4()
    connection.execute(entries.insert().values(id=eid, source='skill', name='existing', mock_payload='legacy'))
    connection.execute(calls.insert().values(id=cid, result_ref='preserved'))
    module_spec = importlib.util.spec_from_file_location('migration_0021', ROOT / 'backend/migrations/versions/0021_skill_capabilities.py')
    migration = importlib.util.module_from_spec(module_spec)
    module_spec.loader.exec_module(migration)
    context = MigrationContext.configure(connection)
    with Operations.context(context):
        migration.upgrade()
        assert {'manifest', 'content_sha256', 'access'} <= {col['name'] for col in sa.inspect(connection).get_columns('capability_entries')}
        migration.downgrade()
        assert 'manifest' not in {col['name'] for col in sa.inspect(connection).get_columns('capability_entries')}
        migration.upgrade()
    assert connection.execute(sa.select(entries.c.mock_payload).where(entries.c.id == eid)).scalar_one() == 'legacy'
    assert connection.execute(sa.select(calls.c.result_ref).where(calls.c.id == cid)).scalar_one() == 'preserved'


def test_sqlite_migration_roundtrip(tmp_path):
    engine = sa.create_engine('sqlite:///' + str(tmp_path / 'migration.sqlite'))
    try:
        with engine.begin() as connection:
            roundtrip(connection)
    finally:
        engine.dispose()


def test_postgres_migration_roundtrip():
    if os.environ.get('WENYUAN_TEST_POSTGRES') != '1':
        pytest.skip('requires explicitly enabled disposable PostgreSQL schema')
    engine = sa.create_engine(Settings().database_url)
    schema = 'skill_migration_' + uuid4().hex
    try:
        with engine.begin() as connection:
            connection.execute(sa.text('CREATE SCHEMA ' + schema))
            connection.execute(sa.text('SET LOCAL search_path TO ' + schema))
            roundtrip(connection)
            connection.execute(sa.text('DROP SCHEMA ' + schema + ' CASCADE'))
    finally:
        engine.dispose()


def test_postgres_full_history_upgrade_and_skill_roundtrip():
    if os.environ.get('WENYUAN_TEST_POSTGRES') != '1':
        pytest.skip('requires explicitly enabled disposable PostgreSQL schema')
    from alembic.config import Config
    from alembic.script import ScriptDirectory
    engine = sa.create_engine(Settings().database_url)
    schema = 'skill_history_' + uuid4().hex
    try:
        with engine.begin() as connection:
            connection.execute(sa.text('CREATE SCHEMA ' + schema))
            connection.execute(sa.text('SET LOCAL search_path TO ' + schema))
            config = Config()
            config.set_main_option('script_location', str(ROOT / 'backend/migrations'))
            scripts = ScriptDirectory.from_config(config)
            context = MigrationContext.configure(connection)
            with Operations.context(context):
                for revision in reversed(list(scripts.walk_revisions(base='base', head='heads'))):
                    revision.module.upgrade()
                assert 'capability_grants' in sa.inspect(connection).get_table_names()
                scripts.get_revision('0025_task_dock_terminal').module.downgrade()
                scripts.get_revision('0024_conversational_sop_runtime').module.downgrade()
                task_revision = scripts.get_revision('0022_skill_tasks')
                task_revision.module.downgrade()
                assert 'skill_tasks' not in sa.inspect(connection).get_table_names()
                revision = scripts.get_revision('0021_skill_capabilities')
                revision.module.downgrade()
                revision.module.upgrade()
                task_revision.module.upgrade()
                scripts.get_revision('0024_conversational_sop_runtime').module.upgrade()
                scripts.get_revision('0025_task_dock_terminal').module.upgrade()
            connection.execute(sa.text('DROP SCHEMA ' + schema + ' CASCADE'))
    finally:
        with engine.begin() as connection:
            connection.execute(sa.text('DROP SCHEMA IF EXISTS ' + schema + ' CASCADE'))
        engine.dispose()


def test_sqlite_task_migration_preserves_parent_rows(tmp_path):
    engine = sa.create_engine('sqlite:///'+str(tmp_path/'tasks.sqlite'))
    try:
        with engine.begin() as connection:
            metadata = sa.MetaData()
            parents = [sa.Table(name, metadata, sa.Column('id', sa.Uuid(), primary_key=True))
                for name in ('sessions', 'messages', 'capability_entries')]
            metadata.create_all(connection)
            retained_id = uuid4()
            connection.execute(parents[0].insert().values(id=retained_id))
            spec = importlib.util.spec_from_file_location('task_migration', ROOT/'backend/migrations/versions/0022_skill_tasks.py')
            migration = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(migration)
            with Operations.context(MigrationContext.configure(connection)):
                migration.upgrade()
                assert 'skill_interactions' in sa.inspect(connection).get_table_names()
                migration.downgrade()
                assert 'skill_tasks' not in sa.inspect(connection).get_table_names()
                migration.upgrade()
            assert connection.scalar(sa.select(parents[0].c.id)) == retained_id
    finally:
        engine.dispose()
