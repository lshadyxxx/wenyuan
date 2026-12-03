"""No registration endpoint: only the administrator creates member accounts."""
import asyncio
import secrets
from uuid import UUID
from datetime import UTC, datetime
from fastapi import APIRouter, Depends, Request, Response
from sqlalchemy import select
from app.api.dependencies import get_session
from app.api.auth import require_account, require_admin, password_hash
from app.api.v1.accounts.schemas import (AccountPage, AccountView, AuthView, ChangePassword,
    CreateAccount, CredentialView, EnabledInput, LoginInput)
from app.core.errors import ApiError
from app.modules.accounts.models import Account
from app.modules.accounts import service
from app.modules.accounts.passwords import verify_password

router = APIRouter(prefix='/api/v1', tags=['accounts'])


def cookie(response, token, settings):
    response.set_cookie(service.COOKIE, token, max_age=30*24*60*60, httponly=True,
        secure=settings.auth_cookie_secure, samesite='strict', path='/')
    response.headers['Cache-Control'] = 'no-store'


def auth_view(account, login):
    return AuthView(account=AccountView.model_validate(account), expires_at=login.expires_at, csrf_token=login.csrf_token)


@router.post('/auth/login', response_model=AuthView)
async def login(payload: LoginInput, request: Request, response: Response, db=Depends(get_session)):
    if request.headers.get('sec-fetch-site') == 'cross-site':
        raise ApiError(403, 'cross_site_login', '请从当前站点登录。')
    username = payload.username.strip().lower()
    address = request.client.host if request.client else 'unknown'
    await service.throttle(db, username, address)
    account = await db.scalar(select(Account).where(Account.username == username))
    encoded = account.password_hash if account else request.app.state.dummy_password_hash
    async with request.app.state.password_slots:
        valid = await asyncio.to_thread(verify_password, payload.password, encoded)
    await db.rollback()
    # Re-read under the account lock, so a reset/disable wins over stale verification.
    account = await db.scalar(select(Account).where(Account.username == username).with_for_update().execution_options(populate_existing=True))
    if not account or not valid or not account.enabled or account.password_hash != encoded:
        raise ApiError(401, 'invalid_credentials', '用户名或密码错误，或账号已停用。')
    await service.clear_throttle(db, username, address)
    old_token = request.cookies.get(service.COOKIE)
    if old_token:
        from sqlalchemy import delete
        from app.modules.accounts.models import LoginSession
        await db.execute(delete(LoginSession).where(LoginSession.token_hash == service.digest(old_token)))
    token, session = await service.issue_login(db, account)
    await db.commit()
    cookie(response, token, request.app.state.settings)
    return auth_view(account, session)


@router.get('/auth/me', response_model=AuthView)
async def me(request: Request, response: Response, account=Depends(require_account)):
    response.headers['Cache-Control'] = 'no-store'
    return auth_view(account, request.state.login)


@router.post('/auth/logout', status_code=204)
async def logout(request: Request, response: Response, account=Depends(require_account), db=Depends(get_session)):
    from sqlalchemy import delete
    from app.modules.accounts.models import LoginSession
    await db.execute(delete(LoginSession).where(LoginSession.token_hash == service.digest(request.cookies[service.COOKIE])))
    await db.commit()
    response.delete_cookie(service.COOKIE, path='/', httponly=True, secure=request.app.state.settings.auth_cookie_secure, samesite='strict')
    response.headers['Cache-Control'] = 'no-store'


@router.post('/auth/password', response_model=AuthView)
async def change_password(payload: ChangePassword, request: Request, response: Response,
        account=Depends(require_account), db=Depends(get_session)):
    async with request.app.state.password_slots:
        valid = await asyncio.to_thread(verify_password, payload.current_password, account.password_hash)
    if not valid:
        raise ApiError(400, 'current_password_invalid', '当前密码不正确，请重试。')
    if payload.password == payload.current_password:
        raise ApiError(422, 'password_unchanged', '新密码不能与当前密码相同。')
    account.password_hash = await password_hash(request, payload.password)
    account.must_change_password, account.updated_at = False, datetime.now(UTC)
    await service.revoke(db, account.id)
    await service.cancel_account_runs(db, account.id, 'password_changed', '密码已修改，请重新发起问题。')
    token, session = await service.issue_login(db, account)
    await db.commit()
    cookie(response, token, request.app.state.settings)
    return auth_view(account, session)


@router.get('/accounts', response_model=AccountPage)
async def accounts(response: Response, admin=Depends(require_admin), db=Depends(get_session)):
    response.headers['Cache-Control'] = 'no-store'
    return {'items': (await db.scalars(select(Account).order_by(Account.created_at, Account.id))).all()}


@router.post('/accounts', response_model=CredentialView, status_code=201)
async def create(payload: CreateAccount, request: Request, response: Response, admin=Depends(require_admin), db=Depends(get_session)):
    temporary = secrets.token_urlsafe(18)
    item = await service.create_account(db, payload.username, await password_hash(request, temporary))
    response.headers['Cache-Control'] = 'no-store'
    return {'account': item, 'temporary_password': temporary}


@router.patch('/accounts/{account_id}', response_model=AccountView)
async def enabled(account_id: UUID, payload: EnabledInput, admin=Depends(require_admin), db=Depends(get_session)):
    return await service.set_enabled(db, account_id, payload.enabled)


@router.post('/accounts/{account_id}/reset-password', response_model=CredentialView)
async def reset(account_id: UUID, request: Request, response: Response, admin=Depends(require_admin), db=Depends(get_session)):
    item = await db.get(Account, account_id)
    if not item:
        raise ApiError(404, 'account_not_found', '账号不存在。')
    if item.role == 'admin':
        raise ApiError(409, 'admin_protected', '请通过个人设置改密；忘记管理员密码时使用本机恢复命令。')
    temporary = secrets.token_urlsafe(18)
    item = await service.reset_password(db, account_id, await password_hash(request, temporary))
    response.headers['Cache-Control'] = 'no-store'
    return {'account': item, 'temporary_password': temporary}
