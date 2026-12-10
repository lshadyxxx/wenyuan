"""trace_spans migration: upgrade/downgrade/upgrade on SQLite, and PostgreSQL when enabled."""
import importlib.util
import os
from pathlib import Path
from uuid import uuid4

import pytest
import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations

from app.core.config import Settings
from app.modules.telemetry.models import TraceSpan

ROOT = Path(__file__).resolve().parents[3]
INDEXES = {'ix_trace_spans_trace_started', 'ix_trace_spans_account_started',
    'ix_trace_spans_started', 'ix_trace_spans_purpose_started'}


def load():
    spec = importlib.util.spec_from_file_location('migration_0027',
        ROOT / 'backend/migrations/versions/0027_trace_spans.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def roundtrip(connection):
    migration = load()
    assert migration.down_revision == '0026_capability_enabled'
    with Operations.context(MigrationContext.configure(connection)):
        migration.upgrade()
        inspector = sa.inspect(connection)
        columns = {column['name'] for column in inspector.get_columns('trace_spans')}
        assert columns == {column.name for column in TraceSpan.__table__.columns}
        assert {index['name'] for index in inspector.get_indexes('trace_spans')} == INDEXES
        migration.downgrade()
        assert 'trace_spans' not in sa.inspect(connection).get_table_names()
        migration.upgrade()
    # Insert through the mapped table: SQLite reflection loses the Uuid type.
    table = TraceSpan.__table__
    connection.execute(table.insert().values(id=uuid4(), kind='chat', operation='chat', purpose='plan',
        started_at=sa.func.now(), duration_ms=1, status='ok'))
    row = connection.execute(sa.select(table.c.background, table.c.content_captured)).one()
    assert tuple(row) == (False, False)


def test_sqlite_trace_spans_roundtrip(tmp_path):
    engine = sa.create_engine('sqlite:///' + (tmp_path / 'migration.sqlite').as_posix())
    try:
        with engine.begin() as connection:
            roundtrip(connection)
    finally:
        engine.dispose()


def test_postgres_trace_spans_roundtrip():
    if os.environ.get('WENYUAN_TEST_POSTGRES') != '1':
        pytest.skip('requires explicitly enabled disposable PostgreSQL schema')
    engine = sa.create_engine(Settings().database_url)
    schema = 'trace_migration_' + uuid4().hex
    try:
        with engine.begin() as connection:
            connection.execute(sa.text('CREATE SCHEMA ' + schema))
            connection.execute(sa.text('SET LOCAL search_path TO ' + schema))
            roundtrip(connection)
            connection.execute(sa.text('DROP SCHEMA ' + schema + ' CASCADE'))
    finally:
        with engine.begin() as connection:
            connection.execute(sa.text('DROP SCHEMA IF EXISTS ' + schema + ' CASCADE'))
        engine.dispose()


def test_price_settings_accept_empty_values():
    settings = Settings(_env_file=None, trace_price_input_cny_per_mtoken='',
        trace_price_output_cny_per_mtoken=' ')
    assert settings.trace_price_input_cny_per_mtoken is None
    assert settings.trace_price_output_cny_per_mtoken is None
    priced = Settings(_env_file=None, trace_price_input_cny_per_mtoken='2',
        trace_price_output_cny_per_mtoken='3.5')
    assert str(priced.trace_price_output_cny_per_mtoken) == '3.5'
    defaults = Settings(_env_file=None)
    assert (defaults.trace_capture_content, defaults.trace_content_retention_days,
        defaults.trace_metadata_retention_days, defaults.trace_content_bucket,
        defaults.trace_stream_usage) == (False, 7, 180, 'wenyuan-trace-content', True)


def test_sqlite_memory_job_trace_roundtrip(tmp_path):
    spec = importlib.util.spec_from_file_location('migration_0028',
        ROOT / 'backend/migrations/versions/0028_memory_job_trace.py')
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)
    assert migration.down_revision == '0027_trace_spans'
    engine = sa.create_engine('sqlite:///' + (tmp_path / 'jobs.sqlite').as_posix())
    try:
        with engine.begin() as connection:
            jobs = sa.Table('memory_jobs', sa.MetaData(), sa.Column('id', sa.String(36), primary_key=True),
                sa.Column('kind', sa.String(24)))
            jobs.create(connection)
            connection.execute(jobs.insert().values(id='kept', kind='capture'))
            with Operations.context(MigrationContext.configure(connection)):
                migration.upgrade()
                assert 'trace_id' in {c['name'] for c in sa.inspect(connection).get_columns('memory_jobs')}
                migration.downgrade()
                assert 'trace_id' not in {c['name'] for c in sa.inspect(connection).get_columns('memory_jobs')}
                migration.upgrade()
            assert connection.execute(sa.text('SELECT kind, trace_id FROM memory_jobs')).one() == ('capture', None)
    finally:
        engine.dispose()
