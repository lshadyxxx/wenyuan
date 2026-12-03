"""Authentication and explicit read-only policy for the shared knowledge space."""
import asyncio
import hmac
from fastapi import Depends, Request
from app.api.dependencies import get_session
from app.core.errors import ApiError
from app.modules.accounts import service


async def password_hash(request, password):
    from app.modules.accounts.passwords import hash_password
    async with request.app.state.password_slots:
        return await asyncio.to_thread(hash_password, password)


async def require_account(request: Request, db=Depends(get_session)):
    account, login = await service.authenticate(db, request.cookies.get(service.COOKIE))
    if request.method not in {'GET', 'HEAD', 'OPTIONS'}:
        if not hmac.compare_digest(request.headers.get('x-csrf-token', ''), login.csrf_token):
            raise ApiError(403, 'csrf_invalid', '请求验证失效，请刷新页面后重试。')
        # Serialize mutable requests against disable/reset, including submissions.
        from sqlalchemy import select
        from app.modules.accounts.models import Account
        account = await db.scalar(select(Account).where(Account.id == account.id).with_for_update().execution_options(populate_existing=True))
        await service.authenticate(db, request.cookies.get(service.COOKIE))
    request.state.account, request.state.login = account, login
    db.info['principal_id'] = account.id
    return account


async def require_ready(account=Depends(require_account)):
    if account.must_change_password:
        raise ApiError(403, 'password_change_required', '请先修改临时密码。')
    return account


async def require_admin(account=Depends(require_ready)):
    if account.role != 'admin':
        raise ApiError(403, 'admin_required', '此操作仅限管理员。')
    return account


# Exact route templates rather than prefix rules: new endpoints fail closed.
SHARED_READS = {
    '/api/v1/knowledge-bases', '/api/v1/knowledge-bases/overview',
    '/api/v1/knowledge-bases/{knowledge_base_id}',
    '/api/v1/knowledge-bases/{knowledge_base_id}/documents',
    '/api/v1/upload-capabilities', '/api/v1/files/{file_id}', '/api/v1/files/{file_id}/view',
    '/api/v1/documents/{document_id}/generations/{generation_id}/resources/{resource_id}',
}


async def require_business(request: Request, account=Depends(require_ready)):
    path = request.scope['route'].path
    if path in {'/api/v1/skill-tasks/{task_id}', '/api/v1/skill-tasks/{task_id}/respond',
            '/api/v1/skill-tasks/{task_id}/commands', '/api/v1/skill-task-commands/{command_id}'}:
        return account  # Task services enforce account, session, grant and version.
    if (path.startswith('/api/v1/sessions') or path.startswith('/api/v1/runs')
            or path.startswith('/api/v1/memory')):
        return account  # All operations below enforce the owner's private scope.
    if request.method in {'GET', 'HEAD'} and path in SHARED_READS:
        return account
    if account.role != 'admin':
        raise ApiError(403, 'admin_required', '共享资料由管理员维护。')
    return account


async def stream_authorized(request):
    """Fresh transaction per poll/chunk; never reuse an old identity-map snapshot."""
    try:
        async with request.app.state.session_factory() as db:
            account, _ = await service.authenticate(db, request.cookies.get(service.COOKIE))
            return not account.must_change_password
    except ApiError:
        return False
