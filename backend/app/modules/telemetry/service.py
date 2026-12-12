"""Read-side queries for runs, run spans and usage. Metadata only, never content.

Administrators see every account. Members see only their own runs and usage;
another account's run is reported as not found so its existence is not revealed.
"""
from datetime import UTC, date, timedelta
from uuid import UUID

from sqlalchemy import and_, case, func, or_, select

from app.core.errors import ApiError
from app.core.identity import SHARED_WORKSPACE_ID
from app.modules.accounts.models import Account
from app.modules.capabilities.models import CapabilityEntry
from app.modules.conversations.models import Message, QASession
from app.modules.conversations.service import decode_cursor, page_cursor
from app.modules.telemetry import usage as periods
from app.modules.telemetry.models import TraceSpan

STATUS = {'queued': 'running', 'running': 'running', 'stopping': 'running', 'succeeded': 'succeeded',
    'failed': 'failed', 'cancelled': 'cancelled', 'interrupted': 'interrupted'}
STATES = {status: tuple(state for state, mapped in STATUS.items() if mapped == status) for status in set(STATUS.values())}


def _admin(account):
    return account.role == 'admin'


def _utc(value):
    return value if value.tzinfo is not None else value.replace(tzinfo=UTC)


def _span_totals():
    chat = TraceSpan.kind == 'chat'
    missing = and_(chat, or_(TraceSpan.input_tokens.is_(None), TraceSpan.output_tokens.is_(None)))
    return (select(TraceSpan.trace_id.label('trace_id'),
            func.sum(case((chat, 1), else_=0)).label('model_calls'),
            func.sum(case((TraceSpan.kind == 'tool', 1), else_=0)).label('tool_calls'),
            func.sum(TraceSpan.input_tokens).label('input_tokens'),
            func.sum(TraceSpan.output_tokens).label('output_tokens'),
            func.sum(TraceSpan.cost_micro).label('cost_micro'),
            func.sum(case((missing, 1), else_=0)).label('missing_usage'))
        .where(TraceSpan.trace_id.is_not(None)).group_by(TraceSpan.trace_id).subquery())


async def _skill_names(db, contexts):
    ids = set()
    for context in contexts:
        entry = (context.get('skill') or {}).get('entry_id')
        if entry:
            try:
                ids.add(UUID(entry))
            except ValueError:
                pass
    if not ids:
        return {}
    rows = (await db.execute(select(CapabilityEntry.id, CapabilityEntry.name, CapabilityEntry.manifest)
        .where(CapabilityEntry.id.in_(ids)))).all()
    return {str(row.id): (row.manifest or {}).get('display_name') or row.name for row in rows}


async def runs(db, account, *, date_from: date | None, date_to: date | None, account_id: UUID | None,
        status: str | None, missing_usage: bool | None, limit: int, cursor: str | None):
    totals = _span_totals()
    query = (select(Message.id, Message.created_at, Message.updated_at, Message.run_state,
            Message.execution_context, QASession.principal_id, Account.username,
            func.coalesce(totals.c.model_calls, 0), func.coalesce(totals.c.tool_calls, 0),
            totals.c.input_tokens, totals.c.output_tokens, totals.c.cost_micro,
            func.coalesce(totals.c.missing_usage, 0), Message.error)
        .join(QASession, QASession.id == Message.session_id)
        .outerjoin(Account, Account.id == QASession.principal_id)
        .outerjoin(totals, totals.c.trace_id == Message.id)
        .where(Message.role == 'assistant', QASession.workspace_id == SHARED_WORKSPACE_ID))
    if not _admin(account):
        query = query.where(QASession.principal_id == account.id)
    elif account_id is not None:
        query = query.where(QASession.principal_id == account_id)
    if date_from is not None:
        query = query.where(Message.created_at >= periods.day_start(date_from).astimezone(UTC))
    if date_to is not None:
        query = query.where(Message.created_at < periods.day_start(date_to + timedelta(days=1)).astimezone(UTC))
    if status is not None:
        query = query.where(Message.run_state.in_(STATES[status]))
    if missing_usage is not None:
        missing = func.coalesce(totals.c.missing_usage, 0)
        query = query.where(missing > 0 if missing_usage else missing == 0)
    if cursor:
        stamp, identifier = decode_cursor(cursor)
        stamp = stamp.astimezone(UTC)
        query = query.where(or_(Message.created_at < stamp,
            and_(Message.created_at == stamp, Message.id < identifier)))
    rows = (await db.execute(query.order_by(Message.created_at.desc(), Message.id.desc()).limit(limit + 1))).all()
    page = rows[:limit]
    names = await _skill_names(db, [row.execution_context or {} for row in page])
    items = []
    for row in page:
        context = row.execution_context or {}
        skill = context.get('skill') or {}
        is_skill = bool(context.get('skill_task') or skill)
        mapped = STATUS.get(row.run_state, 'running')
        error = row.error or {}
        error_code = error.get('code') or None
        created, updated = _utc(row.created_at), _utc(row.updated_at)
        items.append(dict(id=row.id, account_id=row.principal_id, username=row.username,
            started_at=created, kind='skill' if is_skill else 'qa',
            skill_name=(names.get(skill.get('entry_id')) or skill.get('name')) if is_skill else None,
            model_calls=int(row[7]), tool_calls=int(row[8]), input_tokens=row.input_tokens,
            output_tokens=row.output_tokens, cost_micro=row.cost_micro,
            currency='CNY' if row.cost_micro is not None else None,
            duration_ms=None if mapped == 'running' else max(0, int((updated - created).total_seconds() * 1000)),
            status=mapped, error_code=error_code, error_message=error.get('message') if error_code else None,
            missing_usage=int(row[12])))
    next_cursor = page_cursor(_utc(page[-1].created_at), page[-1].id) if len(rows) > limit else None
    return dict(items=items, next_cursor=next_cursor)


async def run_spans(db, account, run_id: UUID):
    query = (select(Message.id).join(QASession, QASession.id == Message.session_id)
        .where(Message.id == run_id, Message.role == 'assistant', QASession.workspace_id == SHARED_WORKSPACE_ID))
    if not _admin(account):
        query = query.where(QASession.principal_id == account.id)
    if await db.scalar(query) is None:
        raise ApiError(404, 'run_not_found', '运行不存在。')
    rows = (await db.scalars(select(TraceSpan).where(TraceSpan.trace_id == run_id)
        .order_by(TraceSpan.started_at, TraceSpan.id))).all()
    return dict(run_id=run_id, items=[dict(id=row.id, kind=row.kind, operation=row.operation,
        purpose=row.purpose, method=row.method, request_model=row.request_model,
        response_model=row.response_model, tool_name=row.tool_name, input_tokens=row.input_tokens,
        output_tokens=row.output_tokens, cost_micro=row.cost_micro, currency=row.currency,
        started_at=_utc(row.started_at), duration_ms=row.duration_ms, first_token_ms=row.first_token_ms,
        status=row.status, error_code=row.error_code, finish_reason=row.finish_reason,
        background=row.background) for row in rows])


async def usage(db, account, value: date | None):
    value = value or periods.today()
    admin = _admin(account)
    result = dict(date=value)
    for name, (start, end) in (('day', periods.day_window(value)), ('month', periods.month_window(value))):
        workspace, accounts = await periods.period_totals(db, start, end,
            account_id=None if admin else account.id)
        result[name] = dict(start=start.date(), end=end.date(),
            workspace_tokens=workspace['tokens'] if admin else None,
            workspace_missing_usage=workspace['missing_usage'] if admin else None,
            accounts=accounts if admin else [item for item in accounts if item['account_id'] == account.id]
                or [dict(account_id=account.id, username=account.username, tokens=0, missing_usage=0)])
    return result
