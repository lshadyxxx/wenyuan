"""Account transactions, bootstrap ownership and immediately revocable logins."""
import hashlib
import secrets
from datetime import UTC, datetime, timedelta
from uuid import uuid4
from sqlalchemy import delete, select, update, text
from sqlalchemy.exc import IntegrityError
from app.core.errors import ApiError
from app.core.identity import SHARED_WORKSPACE_ID
from app.modules.accounts.models import Account, LoginSession, LoginThrottle
from app.modules.conversations.models import QASession, Message
from app.modules.qa.service import ACTIVE, event

COOKIE = 'wenyuan_session'
LOGIN_DAYS = 30


def utc(value):
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


async def bootstrap(factory, settings, hasher):
    async with factory() as db, db.begin():
        # A transaction advisory lock serializes API processes during first boot.
        if db.bind.dialect.name == 'postgresql':
            await db.execute(text('SELECT pg_advisory_xact_lock(48290173)'))
        admin = await db.scalar(select(Account).where(Account.role == 'admin'))
        if admin:
            return admin.id
        if await db.scalar(select(Account.id).limit(1)):
            raise RuntimeError('An administrator is missing; use the local recovery command.')
        from app.api.v1.accounts.schemas import validate_username, validate_password
        if not settings.auth_bootstrap_username or not settings.auth_bootstrap_password:
            raise RuntimeError('Set AUTH_BOOTSTRAP_USERNAME and AUTH_BOOTSTRAP_PASSWORD for the first startup.')
        username = validate_username(settings.auth_bootstrap_username)
        validate_password(settings.auth_bootstrap_password)
        admin = Account(id=uuid4(), username=username, role='admin', password_hash=await hasher(settings.auth_bootstrap_password))
        db.add(admin)
        await db.flush()
        # Frozen historical execution_context is evidence: never rewrite it.
        await db.execute(update(QASession).where(QASession.workspace_id == SHARED_WORKSPACE_ID,
            QASession.principal_id.is_(None)).values(principal_id=admin.id, memory_subject_id=admin.id))
        # Anonymous executions must not continue across the ownership cutover.
        runs = (await db.scalars(select(Message).join(QASession).where(
            QASession.principal_id == admin.id, Message.run_state.in_(ACTIVE)).with_for_update(of=Message))).all()
        for run in runs:
            cancel(run, db, 'identity_migrated', '账号体系已启用，请重新发起问题。')
        return admin.id


def cancel(run, db, code, message):
    run.cancel_requested_at = datetime.now(UTC)
    run.run_state, run.stage, run.lease_until = 'cancelled', 'finished', None
    run.lease_epoch += 1
    run.error = {'code': code, 'message': message}
    event(db, run, 'run_finished', {'run_state': 'cancelled', 'error': run.error})


async def authenticate(db, token):
    if not token or len(token) > 128:
        raise ApiError(401, 'authentication_required', '请先登录。')
    row = (await db.execute(select(Account, LoginSession).join(LoginSession).where(
        LoginSession.token_hash == digest(token), LoginSession.expires_at > datetime.now(UTC), Account.enabled.is_(True)))).first()
    if not row:
        raise ApiError(401, 'authentication_required', '登录已失效，请重新登录。')
    return row


async def issue_login(db, account):
    token = secrets.token_urlsafe(48)
    csrf_token = secrets.token_urlsafe(32)
    stamp = datetime.now(UTC)
    await db.execute(delete(LoginSession).where(LoginSession.account_id == account.id, LoginSession.expires_at <= stamp))
    login = LoginSession(token_hash=digest(token), account_id=account.id, csrf_token=csrf_token,
        created_at=stamp, expires_at=stamp + timedelta(days=LOGIN_DAYS))
    db.add(login)
    return token, login


async def throttle(db, username, address):
    stamp = datetime.now(UTC)
    # Both account and origin budgets persist across API restarts and replicas.
    await db.execute(delete(LoginThrottle).where(LoginThrottle.window_started_at < stamp - timedelta(days=1)))
    for raw, limit in [('user:' + username, 10), ('ip:' + address, 60)]:
        key = digest(raw)
        row = await db.scalar(select(LoginThrottle).where(LoginThrottle.key == key).with_for_update())
        if not row:
            try:
                async with db.begin_nested():
                    row = LoginThrottle(key=key, attempts=0, window_started_at=stamp)
                    db.add(row)
                    await db.flush()
            except IntegrityError:
                row = await db.scalar(select(LoginThrottle).where(LoginThrottle.key == key).with_for_update())
        if utc(row.window_started_at) <= stamp - timedelta(minutes=15):
            row.attempts, row.window_started_at = 0, stamp
        if row.attempts >= limit:
            await db.commit()
            raise ApiError(429, 'login_rate_limited', '登录尝试过多，请在 15 分钟后重试。')
        row.attempts += 1
    await db.commit()


async def create_account(db, username, password_hash):
    item = Account(username=username, password_hash=password_hash, role='member')
    db.add(item)
    try:
        await db.commit()
    except IntegrityError:
        await db.rollback()
        raise ApiError(409, 'username_taken', '用户名已存在，请换一个用户名。') from None
    await db.refresh(item)
    return item


async def clear_throttle(db, username, address):
    # A valid login may reset its own username budget, never the origin budget:
    # otherwise an attacker with one account can erase the IP limit at will.
    await db.execute(delete(LoginThrottle).where(LoginThrottle.key.in_(
        [digest('user:' + username)])))


async def revoke(db, account_id):
    await db.execute(delete(LoginSession).where(LoginSession.account_id == account_id))


async def cancel_account_runs(db, account_id, code, message):
    # Caller already holds the Account lock; executors take the same lock first.
    runs = (await db.scalars(select(Message).join(QASession).where(
        QASession.principal_id == account_id, Message.run_state.in_(ACTIVE)).with_for_update(of=Message))).all()
    for run in runs:
        cancel(run, db, code, message)


async def set_enabled(db, account_id, enabled):
    # Account -> messages is the same lock order used by executor commits.
    item = await db.scalar(select(Account).where(Account.id == account_id).with_for_update())
    if not item:
        raise ApiError(404, 'account_not_found', '账号不存在。')
    if item.role == 'admin':
        raise ApiError(409, 'admin_protected', '唯一管理员不能被停用。')
    item.enabled, item.updated_at = enabled, datetime.now(UTC)
    if not enabled:
        await revoke(db, item.id)
        await cancel_account_runs(db, item.id, 'account_disabled', '账号已停用，回答已停止。')
    await db.commit()
    return item


async def reset_password(db, account_id, password_hash):
    item = await db.scalar(select(Account).where(Account.id == account_id).with_for_update().execution_options(populate_existing=True))
    if not item:
        raise ApiError(404, 'account_not_found', '账号不存在。')
    item.password_hash, item.must_change_password, item.updated_at = password_hash, True, datetime.now(UTC)
    await revoke(db, item.id)
    await cancel_account_runs(db, item.id, 'password_reset', '密码已重置，请重新登录后提问。')
    await db.commit()
    return item
