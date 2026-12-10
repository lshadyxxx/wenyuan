"""Beijing-time day and month windows, and chat token totals inside them.

Usage counts only ``kind = 'chat'`` spans, each by its own ``started_at``. A span
missing either provider token count is excluded and counted as missing usage.
"""
from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import and_, case, func, or_, select

from app.modules.accounts.models import Account
from app.modules.telemetry.models import TraceSpan

BEIJING = ZoneInfo('Asia/Shanghai')


def today() -> date:
    return datetime.now(BEIJING).date()


def day_start(value: date) -> datetime:
    return datetime.combine(value, time(0), BEIJING)


def day_window(value: date):
    return day_start(value), day_start(value + timedelta(days=1))


def month_window(value: date):
    first = value.replace(day=1)
    following = (first + timedelta(days=32)).replace(day=1)
    return day_start(first), day_start(following)


def missing_condition():
    return or_(TraceSpan.input_tokens.is_(None), TraceSpan.output_tokens.is_(None))


def counted_tokens():
    """Input plus output tokens of spans that reported both, else zero."""
    return case((missing_condition(), 0), else_=TraceSpan.input_tokens + TraceSpan.output_tokens)


async def period_totals(db, start: datetime, end: datetime, *, account_id=None):
    """Return ``(workspace, accounts)``; ``account_id`` limits both to one account."""
    # Spans are stored in UTC; SQLite keeps no offset, so compare in UTC on every backend.
    window = and_(TraceSpan.kind == 'chat', TraceSpan.started_at >= start.astimezone(UTC),
        TraceSpan.started_at < end.astimezone(UTC))
    if account_id is not None:
        window = and_(window, TraceSpan.account_id == account_id)
    missing = func.sum(case((missing_condition(), 1), else_=0))
    tokens = func.sum(counted_tokens())
    workspace = (await db.execute(select(func.coalesce(tokens, 0), func.coalesce(missing, 0)).where(window))).one()
    rows = (await db.execute(select(TraceSpan.account_id, Account.username, func.coalesce(tokens, 0),
        func.coalesce(missing, 0)).join(Account, Account.id == TraceSpan.account_id)
        .where(window).group_by(TraceSpan.account_id, Account.username))).all()
    accounts = [dict(account_id=row[0], username=row[1], tokens=int(row[2]), missing_usage=int(row[3]))
        for row in rows]
    accounts.sort(key=lambda item: (-item['tokens'], item['username']))
    return dict(tokens=int(workspace[0]), missing_usage=int(workspace[1])), accounts
