"""Token usage quotas and the alerts raised when usage reaches them.

Quotas only warn; nothing is blocked. Four limits (workspace and per-account, day
and month, Beijing time) share one warning ratio. An alert row records one quota
reaching one level in one period under the limit and ratio in force at the time,
so changing either makes older rows stop being current instead of rewriting them.
Only the highest current level of each quota is shown and counted as unread.
"""
from datetime import UTC, date, datetime
from uuid import UUID, uuid4

from sqlalchemy import BigInteger, and_, func, literal, select
from sqlalchemy.exc import IntegrityError

from app.core.errors import ApiError
from app.modules.accounts.models import Account
from app.modules.telemetry import usage as periods
from app.modules.telemetry.models import TraceSpan, UsageAlert, UsageQuota

SOURCE = 'usage_quota'
WORKSPACE = 'workspace'
DEFAULT_RATIO = 80
LIMITS = (('workspace', 'day', 'workspace_day'), ('workspace', 'month', 'workspace_month'),
    ('account', 'day', 'account_day'), ('account', 'month', 'account_month'))
RANK = {'warn': 1, 'alert': 2}


def _utc(value):
    return value if value is None or value.tzinfo is not None else value.replace(tzinfo=UTC)


def _windows(today: date):
    return {'day': periods.day_window(today), 'month': periods.month_window(today)}


async def load(db) -> UsageQuota | None:
    return await db.get(UsageQuota, 1)


async def view(db) -> dict:
    row = await load(db)
    if row is None:
        return dict(workspace_day=None, workspace_month=None, account_day=None, account_month=None,
            warn_ratio=DEFAULT_RATIO, updated_by=None, updated_at=None)
    username = await db.scalar(select(Account.username).where(Account.id == row.updated_by)) \
        if row.updated_by else None
    return dict(workspace_day=row.workspace_day, workspace_month=row.workspace_month,
        account_day=row.account_day, account_month=row.account_month, warn_ratio=row.warn_ratio,
        updated_by=username, updated_at=_utc(row.updated_at))


def validate(values: dict) -> list[dict]:
    """Field errors for limits (positive integers, month not below day) and the ratio (1-99)."""
    errors = []
    for _, _, field in LIMITS:
        value = values.get(field)
        if value is not None and (isinstance(value, bool) or not isinstance(value, int) or value <= 0):
            errors.append(dict(field=field, code='positive_integer', message='请填写正整数，或留空表示不启用。'))
    for scope in ('workspace', 'account'):
        day, month = values.get(f'{scope}_day'), values.get(f'{scope}_month')
        if (isinstance(day, int) and isinstance(month, int) and day > 0 and month > 0 and month < day):
            errors.append(dict(field=f'{scope}_month', code='month_below_day', message='月额度不能小于日额度。'))
    ratio = values.get('warn_ratio')
    if isinstance(ratio, bool) or not isinstance(ratio, int) or not 1 <= ratio <= 99:
        errors.append(dict(field='warn_ratio', code='ratio_range', message='预警比例须为 1–99 的整数。'))
    return errors


async def save(db, account, values: dict, *, today: date | None = None) -> dict:
    errors = validate(values)
    if errors:
        raise ApiError(422, 'invalid_quota', '额度设置无效。', {'fields': errors})
    row = await load(db)
    if row is None:
        row = UsageQuota(id=1)
        db.add(row)
    for _, _, field in LIMITS:
        setattr(row, field, values.get(field))
    row.warn_ratio = values['warn_ratio']
    row.updated_by, row.updated_at = account.id, datetime.now(UTC)
    await db.flush()
    await evaluate(db, today=today)
    await db.commit()
    return await view(db)


def _level(used: int, limit: int, ratio: int) -> str | None:
    if used >= limit:
        return 'alert'
    if used * 100 >= limit * ratio:
        return 'warn'
    return None


async def _crossed_at(db, start, end, account_id, threshold100: int) -> datetime | None:
    """Start time of the span whose running total first reaches ``threshold100 / 100`` tokens."""
    window = and_(TraceSpan.kind == 'chat', TraceSpan.started_at >= start.astimezone(UTC),
        TraceSpan.started_at < end.astimezone(UTC))
    if account_id is not None:
        window = and_(window, TraceSpan.account_id == account_id)
    running = func.sum(periods.counted_tokens()).over(order_by=(TraceSpan.started_at, TraceSpan.id))
    spans = select(TraceSpan.started_at.label('started_at'), running.label('running')).where(window).subquery()
    # BigInteger bind: limit times ratio exceeds a PostgreSQL integer for limits above ~21M tokens.
    reached = spans.c.running * literal(100, BigInteger) >= literal(threshold100, BigInteger)
    return _utc(await db.scalar(select(func.min(spans.c.started_at)).where(reached)))


async def _usage(db, today: date):
    """``{period: (start, end, workspace_tokens, {account_key: tokens})}`` for the current periods."""
    result = {}
    for period, (start, end) in _windows(today).items():
        workspace, accounts = await periods.period_totals(db, start, end)
        result[period] = (start, end, workspace['tokens'],
            {str(item['account_id']): item['tokens'] for item in accounts})
    return result


async def evaluate(db, *, today: date | None = None) -> int:
    """Insert an alert for each quota that reached a level without a current row. Returns rows added."""
    row = await load(db)
    if row is None:
        return 0
    today = today or periods.today()
    usage = await _usage(db, today)
    existing = set((await db.execute(select(UsageAlert.scope, UsageAlert.account_key, UsageAlert.period,
            UsageAlert.level, UsageAlert.limit_tokens).where(UsageAlert.source_type == SOURCE,
            UsageAlert.warn_ratio == row.warn_ratio,
            UsageAlert.period_start.in_({start.date() for start, *_ in usage.values()})))).all())
    added = 0
    for scope, period, field in LIMITS:
        limit = getattr(row, field)
        if not limit:
            continue
        start, end, workspace, accounts = usage[period]
        targets = [(WORKSPACE, workspace)] if scope == 'workspace' else list(accounts.items())
        for key, used in targets:
            level = _level(used, limit, row.warn_ratio)
            if level is None:
                continue
            # Reaching the limit outright records only the alert; a lower level is implied.
            if any((scope, key, period, have, limit) in existing for have in RANK if RANK[have] >= RANK[level]):
                continue
            threshold100 = limit * 100 if level == 'alert' else limit * row.warn_ratio
            crossed = await _crossed_at(db, start, end, None if key == WORKSPACE else UUID(key), threshold100)
            alert = UsageAlert(id=uuid4(), source_type=SOURCE, scope=scope, account_key=key, period=period,
                period_start=start.date(), level=level, limit_tokens=limit, warn_ratio=row.warn_ratio,
                used_tokens=used, triggered_at=crossed or datetime.now(UTC))
            try:
                async with db.begin_nested():
                    db.add(alert)
            except IntegrityError:
                # Another evaluator recorded the same quota level first.
                continue
            existing.add((scope, key, period, level, limit))
            added += 1
    return added


async def _current(db, today: date):
    """Visible alerts: current period, limit and ratio; highest level per quota."""
    row = await load(db)
    if row is None:
        return [], {}
    usage = await _usage(db, today)
    rows = (await db.scalars(select(UsageAlert).where(UsageAlert.source_type == SOURCE,
        UsageAlert.warn_ratio == row.warn_ratio,
        UsageAlert.period_start.in_({start.date() for start, *_ in usage.values()})))).all()
    best = {}
    for alert in rows:
        field = f'{alert.scope}_{alert.period}'
        if alert.limit_tokens != getattr(row, field, None) or alert.period_start != usage[alert.period][0].date():
            continue
        key = (alert.scope, alert.account_key, alert.period)
        if key not in best or RANK[alert.level] > RANK[best[key].level]:
            best[key] = alert
    return list(best.values()), usage


async def alerts(db, *, today: date | None = None) -> dict:
    current, usage = await _current(db, today or periods.today())
    ids = {UUID(alert.account_key) for alert in current if alert.account_key != WORKSPACE}
    ids |= {alert.acknowledged_by for alert in current if alert.acknowledged_by}
    names = dict((await db.execute(select(Account.id, Account.username).where(Account.id.in_(ids)))).all()) \
        if ids else {}

    def item(alert):
        _, _, workspace, accounts = usage[alert.period]
        account_id = None if alert.account_key == WORKSPACE else UUID(alert.account_key)
        used = workspace if account_id is None else accounts.get(alert.account_key, 0)
        return dict(id=alert.id, scope=alert.scope, account_id=account_id,
            username=names.get(account_id) if account_id else None, period=alert.period,
            period_start=alert.period_start, level=alert.level, limit_tokens=alert.limit_tokens,
            warn_ratio=alert.warn_ratio, used_tokens=used, triggered_at=_utc(alert.triggered_at),
            acknowledged_by=names.get(alert.acknowledged_by) if alert.acknowledged_by else None,
            acknowledged_at=_utc(alert.acknowledged_at))

    def order(alert):
        return (-RANK[alert.level], -_utc(alert.triggered_at).timestamp())
    current.sort(key=order)
    return dict(open=[item(alert) for alert in current if alert.acknowledged_at is None],
        acknowledged=[item(alert) for alert in current if alert.acknowledged_at is not None])


async def unread(db, *, today: date | None = None) -> int:
    current, _ = await _current(db, today or periods.today())
    return sum(alert.acknowledged_at is None for alert in current)


async def acknowledge(db, account, alert_id: UUID | None = None, *, today: date | None = None) -> int:
    """Mark one current alert, or every unread current alert, as acknowledged."""
    current, _ = await _current(db, today or periods.today())
    targets = [alert for alert in current if alert.acknowledged_at is None
        and (alert_id is None or alert.id == alert_id)]
    if alert_id is not None and not any(alert.id == alert_id for alert in current):
        raise ApiError(404, 'alert_not_found', '告警不存在或已不是当前条目。')
    stamp = datetime.now(UTC)
    for alert in targets:
        alert.acknowledged_by, alert.acknowledged_at = account.id, stamp
    await db.commit()
    return len(targets)
