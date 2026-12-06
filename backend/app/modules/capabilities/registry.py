"""Discover configured capabilities and execute explicitly authorized read tools."""
import asyncio
from datetime import UTC, datetime
import hashlib
import json
import time
from uuid import uuid4

from jsonschema import Draft202012Validator, SchemaError, ValidationError
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError

from app.modules.accounts.models import Account
from app.modules.capabilities.models import CapabilityCall, CapabilityEntry, CapabilityGrant
from app.modules.skill_runtime.calculators import CALCULATORS, DATE_INJECTED_CALCULATORS
from app.modules.skill_runtime.mcp_client import McpConnections
from app.modules.capabilities.sources import builtin_entries, discover_sources
from app.modules.skill_runtime.errors import InvocationDisabled, MAX_TOOL_ATTEMPTS, RETRY_DELAYS, exception_code, tool_error
from app.modules.skill_runtime.tools import ToolPayloads

GAP_KIND = 'capability_gap'


def fingerprint(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False, default=str).encode()).hexdigest()


async def granted(db, account, entry_id):
    if account is None or not account.enabled or account.must_change_password:
        return False
    return account.role == 'admin' or await db.get(CapabilityGrant, (account.id, entry_id)) is not None


def executable(entry, entries):
    if entry.source != 'skill':
        return bool(entry.enabled and entry.status == 'registered' and entry.access == 'read'), []
    manifest = entry.manifest or {}
    missing = []
    for name in [*manifest.get('tools', []), *manifest.get('builtins', [])]:
        tool = entries.get(name)
        if tool is None or not tool.enabled or tool.status != 'registered' or tool.access != 'read':
            missing.append(name)
    return bool(entry.enabled and entry.status == 'registered' and not missing), missing


async def invocation_disabled(db, entry_id, skill_id=None):
    """Read live policy even when a run has a cached capability or receipt."""
    ids = [entry_id, skill_id] if skill_id else [entry_id]
    disabled = set(await db.scalars(select(CapabilityEntry.id).where(
        CapabilityEntry.id.in_(ids), CapabilityEntry.enabled.is_(False))))
    if skill_id in disabled:
        return 'skill_disabled'
    if entry_id in disabled:
        return 'tool_disabled'
    return None


class CapabilityRegistry:
    def __init__(self, settings):
        self.settings = settings

    async def call_remote(self, db, entry, args, account, skill, run_id, connections,
                          deadline, max_attempts, on_attempt, release_for_io=False):
        history = []
        for attempt in range(1, min(MAX_TOOL_ATTEMPTS, max_attempts) + 1):
            if deadline is not None and time.monotonic() >= deadline:
                return None, tool_error('tool_budget_exhausted', attempts=len(history)), history
            if skill is not None:
                await db.refresh(account)
                if not await granted(db, account, skill.id):
                    return None, tool_error('grant_revoked', attempts=len(history)), history
            if release_for_io:
                await db.commit()
            disabled = await invocation_disabled(db, entry.id, skill.id if skill else None)
            if disabled:
                return None, tool_error(disabled, attempts=len(history)), history
            try:
                async def before_dispatch():
                    disabled = await invocation_disabled(db, entry.id, skill.id if skill else None)
                    if disabled:
                        raise InvocationDisabled(disabled)
                    if release_for_io:
                        await db.commit()

                async def call():
                    params = (entry.server_id, entry.name.split('.', 1)[1], args)
                    if connections is not None:
                        return await connections.call(*params, before_dispatch=before_dispatch)
                    async with McpConnections(self.settings, account.id, run_id) as own:
                        return await own.call(*params, before_dispatch=before_dispatch)

                async with asyncio.timeout_at(deadline):
                    content, failed = await call()
                if not failed:
                    history.append(dict(attempt=attempt, status='ran'))
                    if on_attempt:
                        await on_attempt(history[-1])
                    return content, None, history
                error = tool_error('tool_failed', attempts=attempt)
                remote = content.get('error') if isinstance(content, dict) else None
                remote_code = remote.get('code') if isinstance(remote, dict) else None
                code = {401:'remote_authentication_failed', 403:'remote_permission_denied',
                    'unauthorized':'remote_authentication_failed', 'forbidden':'remote_permission_denied',
                    'permission_denied':'remote_permission_denied'}.get(remote_code)
                if code:
                    error = tool_error(code, attempts=attempt)
                remote_message = remote.get('message') if isinstance(remote, dict) else content if isinstance(content, str) else None
                if isinstance(remote_message, str):
                    error['remote_detail'] = ToolPayloads(self.settings).clean(remote_message)[:1000]
            except SQLAlchemyError:
                raise
            except Exception as cause:
                code = exception_code(cause)
                if code in ('tool_disabled', 'skill_disabled'):
                    return None, tool_error(code, attempts=len(history)), history
                error = tool_error(code, attempts=attempt)
            delay = RETRY_DELAYS[min(attempt - 1, len(RETRY_DELAYS) - 1)]
            retrying = (error['retryable'] and attempt < min(MAX_TOOL_ATTEMPTS, max_attempts)
                and (deadline is None or time.monotonic() + delay < deadline))
            history.append(dict(attempt=attempt, status='failed', error=error, retrying=retrying))
            if on_attempt:
                await on_attempt(history[-1])
            if not retrying:
                return None, error, history
            await asyncio.sleep(delay)
        return None, tool_error('tool_budget_exhausted'), history

    async def scan(self, db):
        discovered, unavailable = await discover_sources(self.settings)
        rows = list((await db.scalars(select(CapabilityEntry))).all())
        existing = {(row.source, row.name): row for row in rows}
        seen = set()
        counts = dict(added=0, updated=0, missing=0, invalid=0, unavailable=0)
        for raw in [*builtin_entries(), *discovered]:
            key = raw['source'], raw['name']
            seen.add(key)
            row = existing.get(key)
            if row is None:
                row = CapabilityEntry(id=uuid4(), source=key[0], name=key[1], description='')
                db.add(row)
                rows.append(row)
                existing[key] = row
                counts['added'] += 1
            else:
                counts['updated'] += 1
            for field in ('description', 'origin_path', 'server_id', 'access', 'content_sha256', 'manifest', 'status_reason'):
                default = 'read' if field == 'access' else {} if field == 'manifest' else '' if field == 'description' else None
                setattr(row, field, raw.get(field, default))
            row.status = raw.get('status', 'registered')
            row.origin_version = raw.get('content_sha256') or ('mcp-http-v2' if row.source == 'mcp' else 'builtin-v1')
            row.schema_fingerprint = fingerprint(row.manifest)
            row.updated_at = datetime.now(UTC)
        for row in rows:
            if row.source == 'mcp' and row.server_id in unavailable:
                row.status, row.status_reason = 'unavailable', unavailable[row.server_id]
            elif (row.source, row.name) not in seen:
                row.status, row.status_reason = 'missing', 'source_missing'
            row.updated_at = datetime.now(UTC)
        tools = {row.name: row for row in rows if row.source != 'skill'}
        for row in rows:
            if row.source == 'skill' and row.status == 'registered' and any(
                    name in tools and tools[name].access == 'write' for name in row.manifest.get('tools', [])):
                row.status, row.status_reason = 'invalid', 'write_tool_declared'
            if row.status in ('missing', 'invalid', 'unavailable'):
                counts[row.status] += 1
        await db.flush()
        return {**counts, 'scanned': len(seen)}

    async def invoke(self, db, *, entry_id, args, account_id=None, skill_entry_id=None,
                     run_id=None, message_id=None, connections=None, request_date=None, knowledge=None,
                     deadline=None, max_attempts=MAX_TOOL_ATTEMPTS, on_attempt=None, release_for_io=False):
        started = datetime.now(UTC)
        entry = await db.get(CapabilityEntry, entry_id, populate_existing=True)
        account = await db.get(Account, account_id, populate_existing=True) if account_id else None
        code, status, kind, content = None, 'ran', 'error', None
        attempts, history, error = 0, [], None
        skill = await db.get(CapabilityEntry, skill_entry_id, populate_existing=True) if skill_entry_id else None
        if skill_entry_id and (skill is None or not await granted(db, account, skill_entry_id)):
            status, code = 'denied', 'grant_revoked'
        elif skill is not None and entry is not None and entry.name not in [
                *skill.manifest.get('tools', []), *skill.manifest.get('builtins', []),
                *(['kb.search'] if skill.manifest.get('knowledge') else [])]:
            status, code = 'denied', 'tool_not_declared'
        elif skill is None and (account is None or account.role != 'admin' or not account.enabled or account.must_change_password):
            status, code = 'denied', 'admin_required'
        elif skill is not None and not skill.enabled:
            status, code = 'denied', 'skill_disabled'
        elif entry is not None and not entry.enabled:
            status, code = 'denied', 'tool_disabled'
        elif entry is not None and entry.access != 'read':
            status, code = 'denied', 'tool_write_forbidden'
        elif entry is None or entry.source == 'skill' or entry.status != 'registered':
            status, code = 'capability_gap', 'tool_unavailable'
        else:
            try:
                Draft202012Validator(entry.manifest.get('inputSchema', {})).validate(args)
            except (ValidationError, SchemaError, TypeError):
                status, code = 'invalid_arg', 'schema_validation_failed'
            if code is None:
                try:
                    if entry.source == 'builtin':
                        attempts = 1
                        if entry.name in DATE_INJECTED_CALCULATORS and request_date is not None:
                            args = {**args, 'as_of_date': request_date}
                        calculator = CALCULATORS.get(entry.name)
                        if entry.name == 'kb.search' and knowledge is not None:
                            if release_for_io:
                                await db.commit()
                            content, kind = await knowledge(args['query']), 'kb'
                        elif calculator is None:
                            status, code = 'capability_gap', 'runtime_required'
                        else:
                            content, kind = calculator(args), 'calc'
                            if 'error' in content:
                                status, code = 'invalid_arg', content['error']['code']
                    else:
                        content, error, history = await self.call_remote(db, entry, args, account, skill,
                            run_id, connections, deadline, max_attempts, on_attempt, release_for_io)
                        attempts = len(history)
                        kind = 'erp'
                        if error:
                            code = error['code']
                            status = 'denied' if error['category'] == 'permission' else 'timeout' if code == 'tool_timeout' else 'failed'
                except SQLAlchemyError:
                    raise
                except Exception as cause:
                    code = exception_code(cause)
                    status = 'timeout' if code == 'tool_timeout' else 'failed'
        if skill_entry_id and code is None:
            await db.refresh(account)
            if not await granted(db, account, skill_entry_id):
                status, code, content = 'denied', 'grant_revoked', None
        if code:
            error = error or tool_error(code, attempts=attempts)
            if status == 'invalid_arg':
                original = content.get('error') if isinstance(content, dict) else None
                error['category'] = 'arguments'
                error['message'] = '工具参数不符合要求。'
                if isinstance(original, dict) and isinstance(original.get('field'), str):
                    error['field'] = original['field']
                    error['detail'] = f"字段 {original['field']} 未通过计算规则校验。"
                error['suggestion'] = '请根据工具要求修正参数。'
            content = {'error': error}
        ref, digest = str(uuid4()), fingerprint(content)
        db.add(CapabilityCall(id=uuid4(), entry_id=entry_id, account_id=account_id,
            skill_entry_id=skill_entry_id, run_id=run_id, message_id=message_id,
            args_fingerprint=fingerprint(args), status=status, result_kind=kind if status == 'ran' else 'error',
            result_ref=ref, result_sha256=digest, started_at=started, finished_at=datetime.now(UTC), error_code=code))
        await db.flush()
        return {'status': status, 'result_kind': kind if status == 'ran' else GAP_KIND if status == 'capability_gap' else 'error',
            'result_ref': ref, 'result_sha256': digest, 'content': content, 'error_code': code,
            'attempts': attempts, 'attempt_history': history}
