import importlib.util
from pathlib import Path
from uuid import UUID, uuid4
import pytest
import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations


def migration():
    path=Path(__file__).resolve().parents[2]/'migrations/versions/0024_conversational_sop_runtime.py'
    spec=importlib.util.spec_from_file_location('sop_migration',path.resolve())
    mod=importlib.util.module_from_spec(spec);spec.loader.exec_module(mod)
    return mod


def check(connection):
    metadata=sa.MetaData()
    table=sa.Table('skill_tasks',metadata,sa.Column('id',sa.Uuid(),primary_key=True),
        sa.Column('session_id',sa.Uuid(),nullable=False),sa.Column('expires_at',sa.String(60)))
    metadata.create_all(connection)
    tid,sid=uuid4(),uuid4()
    connection.execute(table.insert().values(id=tid,session_id=sid,expires_at='unchanged-expiry'))
    with Operations.context(MigrationContext.configure(connection)):
        mod=migration();mod.upgrade()
        reflected=sa.Table('skill_tasks',sa.MetaData(),autoload_with=connection)
        row=connection.execute(sa.select(reflected)).mappings().one()
        assert UUID(str(row['origin_session_id']))==sid and row['expires_at']=='unchanged-expiry'
        mod.downgrade();mod.upgrade()
        operations=sa.Table('skill_operations',sa.MetaData(),autoload_with=connection)
        operations.c.id.type=sa.Uuid()
        operations.c.task_id.type=sa.Uuid()
        connection.execute(operations.insert().values(id=uuid4(),task_id=tid,operation_key='x',tool_name='test',attempts=1,receipts=[]))
        with pytest.raises(RuntimeError,match='retained'):mod.downgrade()
        assert connection.scalar(sa.select(sa.func.count()).select_from(operations))==1


def test_migration_preserves_expiry_and_refuses_destructive_downgrade(tmp_path):
    engine=sa.create_engine('sqlite:///'+str(tmp_path/'sop.sqlite'))
    with engine.begin() as connection:check(connection)
    engine.dispose()


def test_postgres_migration_preserves_expiry_and_refuses_destructive_downgrade():
    import os
    if os.environ.get('WENYUAN_TEST_POSTGRES')!='1':pytest.skip('isolated PostgreSQL required')
    from app.core.config import Settings
    engine=sa.create_engine(Settings().database_url);schema='sop_migration_'+uuid4().hex
    try:
        with engine.begin() as connection:
            connection.execute(sa.text('CREATE SCHEMA '+schema))
            connection.execute(sa.text('SET LOCAL search_path TO '+schema))
            check(connection)
    finally:
        with engine.begin() as connection:connection.execute(sa.text('DROP SCHEMA IF EXISTS '+schema+' CASCADE'))
        engine.dispose()
