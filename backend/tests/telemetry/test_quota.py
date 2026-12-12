"""Usage quota judgement: levels per limit, current entries, acknowledgement and Beijing periods."""
import asyncio
import importlib.util
from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest
import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.core.errors import ApiError
from app.db.base import Base
from app.modules.accounts.models import Account
from app.modules.telemetry import quota
from app.modules.telemetry.models import TraceSpan, UsageAlert, UsageQuota
from app.modules.telemetry.usage import BEIJING

ROOT = Path(__file__).resolve().parents[3]
DAY = date(2026, 12, 10)
EMPTY = dict(workspace_day=None, workspace_month=None, account_day=None, account_month=None, warn_ratio=80)


def at(day, hour, minute=0):
    return datetime.combine(day, time(hour, minute), BEIJING).astimezone(UTC)


def span(account, started, tokens, **values):
    return {**dict(id=uuid4(), trace_id=uuid4(), account_id=account, kind='chat', operation='chat',
        purpose='answer', started_at=started, duration_ms=1, status='ok', input_tokens=tokens - tokens // 4,
        output_tokens=tokens // 4), **values}


def run(tmp_path, scenario):
    async def main():
        engine = create_async_engine('sqlite+aiosqlite:///' + (tmp_path / 'quota.sqlite').as_posix())
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            factory = async_sessionmaker(engine, expire_on_commit=False)
            async with factory() as db:
                accounts = [Account(id=uuid4(), username=name, password_hash='x', role=role)
                    for name, role in (('admin', 'admin'), ('zhangwei', 'member'), ('lina', 'member'))]
                db.add_all(accounts)
                await db.commit()
            return await scenario(factory, *accounts)
        finally:
            await engine.dispose()
    return asyncio.run(main())


async def add(factory, *rows):
    async with factory() as db, db.begin():
        await db.execute(sa.insert(TraceSpan), list(rows))


async def configure(factory, admin, today=DAY, **values):
    async with factory() as db, db.begin():
        return await quota.save(db, admin, {**EMPTY, **values}, today=today)


async def evaluate(factory, today=DAY):
    async with factory() as db, db.begin():
        return await quota.evaluate(db, today=today)


async def listed(factory, today=DAY):
    async with factory() as db:
        return await quota.alerts(db, today=today), await quota.unread(db, today=today)


async def rows(factory):
    async with factory() as db:
        return (await db.scalars(sa.select(UsageAlert).order_by(UsageAlert.triggered_at))).all()


@pytest.mark.parametrize('field', ['workspace_day', 'workspace_month', 'account_day', 'account_month'])
def test_each_limit_warns_then_alerts(tmp_path, field):
    scope, period = field.split('_')
    # Day spans sit on DAY; month spans sit earlier in the month so only the month limit sees them.
    when = (lambda hour: at(DAY, hour)) if period == 'day' else (lambda hour: at(DAY - timedelta(days=5), hour))

    async def scenario(factory, admin, zhang, lina):
        await configure(factory, admin, **{field: 1000})
        await add(factory, span(zhang.id, when(9), 700))
        assert await evaluate(factory) == 0
        await add(factory, span(zhang.id, when(10), 100))
        assert await evaluate(factory) == 1
        warn, unread = await listed(factory)
        await add(factory, span(zhang.id, when(11), 300))
        assert await evaluate(factory) == 1
        alert, alert_unread = await listed(factory)
        return warn, unread, alert, alert_unread, zhang

    warn, unread, alert, alert_unread, zhang = run(tmp_path, scenario)
    [item] = warn['open']
    assert (item['scope'], item['period'], item['level'], item['limit_tokens'], item['used_tokens']) == (
        scope, period, 'warn', 1000, 800)
    assert item['username'] == (None if scope == 'workspace' else 'zhangwei')
    assert item['triggered_at'] == ((at(DAY, 10) if period == 'day' else at(DAY - timedelta(days=5), 10)))
    assert unread == 1
    # The alert supersedes the warning of the same quota, so one entry stays visible.
    [item] = alert['open']
    assert (item['level'], item['used_tokens'], alert_unread) == ('alert', 1100, 1)


def test_reaching_the_limit_outright_records_only_the_alert(tmp_path):
    async def scenario(factory, admin, zhang, lina):
        await add(factory, span(zhang.id, at(DAY, 9), 1500))
        await configure(factory, admin, account_day=1000)
        return await rows(factory)
    [alert] = run(tmp_path, scenario)
    assert (alert.level, alert.used_tokens, alert.account_key) == ('alert', 1500, alert.account_key)


def test_empty_limits_and_missing_usage_are_not_judged(tmp_path):
    async def scenario(factory, admin, zhang, lina):
        await add(factory, span(zhang.id, at(DAY, 9), 5000),
            span(zhang.id, at(DAY, 10), 5000, input_tokens=None))
        assert await evaluate(factory) == 0  # no quota row yet
        await configure(factory, admin)
        assert await evaluate(factory) == 0  # row with every limit empty
        await configure(factory, admin, workspace_day=6000)
        return await listed(factory)
    (alerts, unread) = run(tmp_path, scenario)
    # 5000 counted tokens; the span without provider usage is excluded.
    assert (alerts['open'][0]['level'], alerts['open'][0]['used_tokens'], unread) == ('warn', 5000, 1)


def test_ratio_change_rejudges_and_old_entries_stop_being_current(tmp_path):
    async def scenario(factory, admin, zhang, lina):
        await add(factory, span(zhang.id, at(DAY, 9), 600))
        await configure(factory, admin, workspace_day=1000)
        before = await listed(factory)
        await configure(factory, admin, workspace_day=1000, warn_ratio=50)
        after = await listed(factory)
        await configure(factory, admin, workspace_day=2000, warn_ratio=50)
        raised = await listed(factory)
        return before, after, raised, await rows(factory)
    before, after, raised, stored = run(tmp_path, scenario)
    assert before == ({'open': [], 'acknowledged': []}, 0)
    [item] = after[0]['open']
    assert (item['level'], item['warn_ratio'], after[1]) == ('warn', 50, 1)
    # A higher limit makes the 1000-token entry stale; 600 is below 50% of 2000.
    assert raised == ({'open': [], 'acknowledged': []}, 0)
    assert len(stored) == 1


def test_acknowledged_entries_leave_unread_and_new_levels_or_accounts_reopen(tmp_path):
    async def scenario(factory, admin, zhang, lina):
        await configure(factory, admin, account_day=1000)
        await add(factory, span(zhang.id, at(DAY, 9), 850))
        await evaluate(factory)
        async with factory() as db, db.begin():
            assert await quota.acknowledge(db, admin, today=DAY) == 1
        acked = await listed(factory)
        await evaluate(factory)
        still = await listed(factory)
        await add(factory, span(lina.id, at(DAY, 10), 900), span(zhang.id, at(DAY, 11), 200))
        await evaluate(factory)
        reopened = await listed(factory)
        async with factory() as db, db.begin():
            target = reopened[0]['open'][0]['id']
            assert await quota.acknowledge(db, admin, target, today=DAY) == 1
            with pytest.raises(ApiError) as missing:
                await quota.acknowledge(db, admin, uuid4(), today=DAY)
        return acked, still, reopened, await listed(factory), missing.value
    acked, still, reopened, single, missing = run(tmp_path, scenario)
    assert acked[1] == 0 and acked[0]['open'] == []
    [done] = acked[0]['acknowledged']
    assert done['acknowledged_by'] == 'admin' and done['acknowledged_at'] is not None
    assert still[1] == 0
    # zhangwei upgrades to alert; lina reaches a warning for the first time.
    assert reopened[1] == 2
    assert [(item['username'], item['level']) for item in reopened[0]['open']] == [
        ('zhangwei', 'alert'), ('lina', 'warn')]
    assert single[1] == 1 and [item['username'] for item in single[0]['open']] == ['lina']
    assert missing.status_code == 404 and missing.code == 'alert_not_found'


def test_periods_switch_at_beijing_midnight_and_month_start(tmp_path):
    last = date(2026, 11, 30)

    async def scenario(factory, admin, zhang, lina):
        await configure(factory, admin, today=last, account_day=1000, account_month=1000)
        # 23:59 Beijing on Nov 30 is 15:59 UTC, still Nov 30 in both zones.
        await add(factory, span(zhang.id, at(last, 23, 59), 1000))
        await evaluate(factory, today=last)
        november = await listed(factory, today=last)
        december = await listed(factory, today=last + timedelta(days=1))
        # 00:01 Beijing on Dec 1 is still Nov 30 in UTC; it belongs to the new day and month.
        await add(factory, span(zhang.id, at(last + timedelta(days=1), 0, 1), 850))
        await evaluate(factory, today=last + timedelta(days=1))
        return november, december, await listed(factory, today=last + timedelta(days=1))
    november, december, next_day = run(tmp_path, scenario)
    assert sorted((item['period'], item['level']) for item in november[0]['open']) == [
        ('day', 'alert'), ('month', 'alert')]
    assert december == ({'open': [], 'acknowledged': []}, 0)
    assert sorted((item['period'], item['level'], item['period_start']) for item in next_day[0]['open']) == [
        ('day', 'warn', date(2026, 12, 1)), ('month', 'warn', date(2026, 12, 1))]


def test_an_evaluator_that_loses_the_race_skips_the_duplicate(tmp_path):
    async def scenario(factory, admin, zhang, lina):
        await add(factory, span(zhang.id, at(DAY, 9), 900))
        await configure(factory, admin, workspace_day=1000)
        # Hide the stored row from the existence check, as a concurrent evaluator would not see it yet.
        async with factory() as db, db.begin():
            real, hidden = db.execute, []

            async def stale(statement, *args, **kwargs):
                result = await real(statement, *args, **kwargs)
                text = str(statement)
                if text.startswith('SELECT') and 'FROM usage_alerts' in text:
                    hidden.append(text)
                    return SimpleNamespace(all=lambda: [])
                return result
            db.execute = stale
            assert await quota.evaluate(db, today=DAY) == 0
        return hidden, await rows(factory)
    hidden, stored = run(tmp_path, scenario)
    assert len(hidden) == 1 and len(stored) == 1


@pytest.mark.parametrize('values, fields', [
    (dict(workspace_day=0), ['workspace_day']),
    (dict(account_day=-5), ['account_day']),
    (dict(workspace_day=True), ['workspace_day']),
    (dict(workspace_day=1000, workspace_month=999), ['workspace_month']),
    (dict(account_day=1000, account_month=999), ['account_month']),
    (dict(warn_ratio=0), ['warn_ratio']),
    (dict(warn_ratio=100), ['warn_ratio']),
    (dict(workspace_month=500, account_day=10), []),
    (dict(workspace_day=1000, workspace_month=1000, warn_ratio=1), []),
    (dict(warn_ratio=99), []),
])
def test_validation(values, fields):
    assert [error['field'] for error in quota.validate({**EMPTY, **values})] == fields


def test_save_records_editor_and_rejects_invalid_values(tmp_path):
    async def scenario(factory, admin, zhang, lina):
        async with factory() as db:
            empty = await quota.view(db)
        saved = await configure(factory, admin, account_day=2000, warn_ratio=70)
        async with factory() as db, db.begin():
            with pytest.raises(ApiError) as invalid:
                await quota.save(db, admin, {**EMPTY, 'account_day': 0}, today=DAY)
        async with factory() as db:
            return empty, saved, invalid.value, (await db.get(UsageQuota, 1)).account_day
    empty, saved, invalid, kept = run(tmp_path, scenario)
    assert empty == {**EMPTY, 'updated_by': None, 'updated_at': None}
    assert (saved['account_day'], saved['warn_ratio'], saved['updated_by']) == (2000, 70, 'admin')
    assert saved['updated_at'] is not None
    assert (invalid.status_code, invalid.code, invalid.details['fields'][0]['field']) == (
        422, 'invalid_quota', 'account_day')
    assert kept == 2000


def test_executor_checks_quota_every_thirty_seconds(monkeypatch):
    from app.modules.qa.executor import Executor
    calls = []

    class Session:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *_):
            return False

        def begin(self):
            return self

    async def fake(db):
        calls.append(db)

    monkeypatch.setattr(quota, 'evaluate', fake)

    async def scenario():
        executor = Executor(lambda: Session(), SimpleNamespace())
        await executor.check_quota()
        await executor.check_quota()
        executor.next_quota_check = 0.0
        await executor.check_quota()
    asyncio.run(scenario())
    assert len(calls) == 2


def test_sqlite_usage_quota_roundtrip(tmp_path):
    spec = importlib.util.spec_from_file_location('migration_0029',
        ROOT / 'backend/migrations/versions/0029_usage_quota.py')
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)
    assert migration.down_revision == '0028_memory_job_trace'
    engine = sa.create_engine('sqlite:///' + (tmp_path / 'migration.sqlite').as_posix())
    try:
        with engine.begin() as connection:
            with Operations.context(MigrationContext.configure(connection)):
                migration.upgrade()
                inspector = sa.inspect(connection)
                for model in (UsageQuota, UsageAlert):
                    columns = {column['name'] for column in inspector.get_columns(model.__tablename__)}
                    assert columns == {column.name for column in model.__table__.columns}
                assert {index['name'] for index in inspector.get_indexes('usage_alerts')} == {'ix_usage_alerts_period'}
                migration.downgrade()
                assert not {'usage_quota', 'usage_alerts'} & set(sa.inspect(connection).get_table_names())
                migration.upgrade()
            connection.execute(UsageQuota.__table__.insert().values(id=1))
            assert connection.execute(sa.select(UsageQuota.__table__.c.warn_ratio)).scalar_one() == 80
    finally:
        engine.dispose()
