"""Account-granted capabilities and administrator operations."""
from uuid import UUID
from sqlalchemy import delete, select
from app.core.errors import ApiError
from app.modules.accounts.models import Account
from app.modules.knowledge_bases.models import KnowledgeBase
from app.modules.capabilities.models import CapabilityEntry, CapabilityGrant, SkillKnowledgeBinding
from app.modules.capabilities.registry import CapabilityRegistry, executable, granted
from app.modules.skill_runtime.loader import load_package, SkillInvalid


def registry_from_settings(settings):
    return CapabilityRegistry(settings)


async def list_entries(db):
    return list((await db.scalars(select(CapabilityEntry).order_by(CapabilityEntry.source, CapabilityEntry.name))).all())


async def bindings(db, entry_id):
    return list((await db.scalars(select(SkillKnowledgeBinding.knowledge_base_id).join(
        KnowledgeBase, KnowledgeBase.id == SkillKnowledgeBinding.knowledge_base_id).where(
        SkillKnowledgeBinding.entry_id == entry_id, KnowledgeBase.deleted_at.is_(None)))).all())


async def describe(db, entry, tools):
    ready, missing = executable(entry, tools)
    manifest = entry.manifest or {}
    ids = await bindings(db, entry.id) if entry.source == 'skill' else []
    grants = list((await db.scalars(select(CapabilityGrant.account_id).where(CapabilityGrant.entry_id == entry.id))).all())
    return {field: getattr(entry, field) for field in ('id', 'source', 'name', 'origin_path',
        'origin_version', 'schema_fingerprint', 'description', 'status', 'server_id', 'access', 'status_reason',
        'content_sha256', 'enabled')} | {'display_name': manifest.get('display_name') or manifest.get('title') or entry.name,
        'domain': manifest.get('domain'), 'executable': ready, 'missing_tools': missing,
        'required_tools': manifest.get('tools', []) if entry.source == 'skill' else [],
        'unavailable_reason': availability_reason(entry, tools, missing),
        'grant_count': len(grants), 'bound_kb_ids': ids, 'inputs': manifest.get('inputs', {})}


def availability_reason(entry, tools, missing):
    if not entry.enabled:
        return '此 Skill 已被管理员停用' if entry.source == 'skill' else '此工具已被管理员停用'
    if entry.status != 'registered':
        return {'missing': '来源缺失', 'unavailable': '来源不可用', 'invalid': '来源配置无效'}.get(entry.status, '当前不可用')
    if entry.source != 'skill' and entry.access != 'read':
        return '问源仅执行只读工具'
    for name in missing:
        tool = tools.get(name)
        if tool is not None and not tool.enabled:
            manifest = tool.manifest or {}
            label = manifest.get('title') or (manifest.get('annotations') or {}).get('title') or name
            return f'{label}已停用'
    if missing:
        return f'所需工具 {missing[0]} 不可用'
    return None


async def require_executable_skill(db, entry):
    if not entry.enabled:
        raise ApiError(409, 'skill_disabled', '此 Skill 已被管理员停用。')
    manifest = entry.manifest or {}
    names = [*manifest.get('tools', []), *manifest.get('builtins', [])]
    tools = {tool.name: tool for tool in await db.scalars(select(CapabilityEntry).where(
        CapabilityEntry.source != 'skill', CapabilityEntry.name.in_(names)
    ).execution_options(populate_existing=True))}
    ready, missing = executable(entry, tools)
    if not ready:
        raise ApiError(409, 'skill_unavailable', availability_reason(entry, tools, missing))


async def list_views(db, account=None):
    entries = await list_entries(db)
    tools = {entry.name: entry for entry in entries if entry.source != 'skill'}
    views = []
    for entry in entries:
        if account is not None and (entry.source != 'skill' or not await granted(db, account, entry.id)):
            continue
        views.append(await describe(db, entry, tools))
    return views


async def get_entry(db, entry_id, *, skill_only=False):
    entry = await db.get(CapabilityEntry, entry_id, populate_existing=True)
    if entry is None:
        raise ApiError(404, 'capability_not_found', '能力不存在。')
    if skill_only and entry.source != 'skill':
        raise ApiError(422, 'skill_required', '此操作仅适用于 Skill。')
    return entry


async def scan(db, settings):
    result = await CapabilityRegistry(settings).scan(db)
    await db.commit()
    return result


async def set_enabled(db, entry_id, enabled):
    entry = await db.get(CapabilityEntry, entry_id, with_for_update=True, populate_existing=True)
    if entry is None:
        raise ApiError(404, 'capability_not_found', '能力不存在。')
    if entry.source not in ('mcp', 'skill'):
        raise ApiError(422, 'capability_toggle_unsupported', '仅支持启停 MCP 工具和 Skill。')
    entry.enabled = enabled
    await db.commit()
    return {'enabled': enabled}


async def detail(db, entry_id, settings):
    entry = await get_entry(db, entry_id)
    entries = await list_entries(db)
    value = await describe(db, entry, {row.name: row for row in entries if row.source != 'skill'})
    value['manifest'] = entry.manifest
    if entry.source == 'skill':
        try:
            package = load_package(entry.origin_path, settings.skill_max_bytes)
            value['body'] = package['body']
        except SkillInvalid:
            value['body'] = ''
        value['tools'] = [{ 'name': name, 'status': next((row.status for row in entries if row.name == name), 'missing')}
            for name in [*entry.manifest.get('tools', []), *entry.manifest.get('builtins', [])]]
    return value


async def replace_grants(db, entry_id, account_ids, admin):
    await get_entry(db, entry_id, skill_only=True)
    accounts = list((await db.scalars(select(Account).where(Account.id.in_(account_ids)))).all())
    if len(accounts) != len(set(account_ids)):
        raise ApiError(422, 'account_not_found', '授权列表包含不存在的账号。')
    await db.execute(delete(CapabilityGrant).where(CapabilityGrant.entry_id == entry_id))
    for account in accounts:
        if account.role != 'admin':
            db.add(CapabilityGrant(account_id=account.id, entry_id=entry_id, granted_by=admin.id))
    await db.commit()
    return [account.id for account in accounts if account.role != 'admin']


async def replace_bindings(db, entry_id, kb_ids):
    await get_entry(db, entry_id, skill_only=True)
    ids = list((await db.scalars(select(KnowledgeBase.id).where(KnowledgeBase.id.in_(kb_ids),
        KnowledgeBase.deleted_at.is_(None)))).all())
    if len(ids) != len(set(kb_ids)):
        raise ApiError(422, 'knowledge_base_not_found', '绑定列表包含不存在的知识库。')
    await db.execute(delete(SkillKnowledgeBinding).where(SkillKnowledgeBinding.entry_id == entry_id))
    for kb_id in ids:
        db.add(SkillKnowledgeBinding(entry_id=entry_id, knowledge_base_id=kb_id))
    await db.commit()
    return ids


async def run_test(db, settings, *, entry_id, args, account_id):
    entry = await db.get(CapabilityEntry, entry_id)
    if entry is not None and entry.source == 'skill':
        raise ApiError(422, 'skill_test_unsupported', '请在聊天中选择 Skill 执行。')
    result = await CapabilityRegistry(settings).invoke(db, entry_id=entry_id, args=args, account_id=account_id)
    await db.commit()
    return result
