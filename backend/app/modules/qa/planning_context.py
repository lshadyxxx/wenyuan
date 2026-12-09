"""Private planning snapshots and versioned, nonsecret configuration identities."""
from copy import deepcopy
from datetime import UTC
import hashlib
import json
import re
from uuid import UUID
from pydantic import ValidationError
from sqlalchemy import select
from app.core.errors import ApiError
from app.modules.conversations.models import Message, QASession
from app.modules.knowledge_bases.models import KnowledgeBase
from app.modules.qa.planning_contracts import (RequestFacts, Source, CapabilityState, PlanningLimits, HistorySummary,
    SkillOption)

REORDER_QUANTITY_REPLY = re.compile(
    r'(?:请\s*)?(?:(?:终审数量|拟通过数量)\s*(?:改为|改成|调整为|为)?\s*[：:]?\s*'
    r'[1-9][0-9]*(?:\s*件)?|(?:(?:按|改按|改为|改成|调整为)\s*)?[1-9][0-9]*\s*件)'
    r'\s*(?:通过|重新评估|评估|重算)?[。！!]?')

PLANNING_KEYS = {'qa_routing_policy','qa_planning_timeout_seconds','qa_planning_max_tasks',
    'qa_planning_max_depth','qa_planning_max_input_bytes',
    'qa_planning_output_max_tokens','qa_rewrite_output_max_tokens',
    'qa_review_output_max_tokens','qa_review_timeout_seconds','qa_review_protocol'}


def fingerprint(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def base_config_hash(settings):
    keys = ('chat_model_name','qa_model_context_tokens','qa_output_max_tokens','qa_safety_tokens',
        'qa_first_token_timeout_seconds','qa_total_timeout_seconds','qa_planning_timeout_seconds',
        'qa_planning_max_tasks','qa_planning_max_depth','qa_planning_max_input_bytes',
        'qa_planning_output_max_tokens','qa_rewrite_output_max_tokens',
        'qa_review_output_max_tokens','qa_review_timeout_seconds','qa_review_protocol')
    if settings.qa_chat_budget_admission == 'tokenizer':
        keys += ('qa_chat_budget_admission', 'qa_tokenizer_margin_ratio', 'qa_tokenizer_margin_tokens',
            'qa_tokenizer_drift_ratio')
    return fingerprint({**{key: getattr(settings, key) for key in keys},
        'chat_endpoint_hash': hashlib.sha256(settings.chat_model_base_url.encode()).hexdigest(),
        'policy_version': 'foundation_v1'})


def path_config_hash(settings, route):
    # dimension_compare / evidence_reasoning use the same KB retrieval path, so
    # they must fingerprint (and be invalidated by) the same retrieval config.
    if route in ('evidence_qa', 'dimension_compare', 'evidence_reasoning'):
        from app.modules.indexing.policy import fingerprint as index_fingerprint
        return fingerprint({'index': index_fingerprint(settings), 'milvus': fingerprint({
            'uri': settings.milvus_uri, 'collection': settings.milvus_collection}),
            'retrieval_timeout': settings.qa_retrieval_timeout_seconds,
            'rerank_endpoint': fingerprint(settings.rerank_model_base_url),
            'rerank_model': settings.rerank_model_name, 'rerank_protocol': settings.rerank_model_protocol,
            'retrieval_agent': {key: value for key, value in settings.model_dump().items()
                if key.startswith('retrieval_')}})
    if route == 'input_processing':
        return fingerprint({'attachment_enabled': settings.attachment_enabled,
            'wait': settings.attachment_wait_timeout_seconds})
    return base_config_hash(settings)


def continuation_payload(payload):
    if payload.clarification_of is not None:
        return {'clarification_of': str(payload.clarification_of)}
    if payload.suggestion_of is not None:
        return {'suggestion_of': payload.suggestion_of.model_dump(mode='json')}
    return None


async def validate_continuation(db, sid, value):
    if not value:
        return
    from app.modules.qa.service import get_run, TERMINAL
    target_id = value.get('clarification_of') or value['suggestion_of']['run_id']
    target = await get_run(db, UUID(target_id))
    if target.session_id != sid:
        raise ApiError(404, 'continuation_not_found', '续问来源不存在或不属于本对话。')
    if target.run_state not in TERMINAL:
        raise ApiError(409, 'continuation_not_ready', '续问来源尚未结束。')
    context = target.result_context or {}
    if 'clarification_of' in value:
        if not context.get('clarification') or not any(
                task.get('outcome') == 'needs_clarification' for task in context.get('task_results', [])):
            raise ApiError(409, 'clarification_not_available', '该回答没有可接续的澄清任务。')
        seen = {str(target.id)}
        current = target
        for _ in range(5):
            previous = (current.execution_context or {}).get('continuation') or {}
            previous_id = previous.get('clarification_of')
            if not previous_id:
                return
            if previous_id in seen or len(seen) >= 5:
                raise ApiError(409, 'continuation_limit', '连续澄清过多，请完整描述当前目标。')
            seen.add(previous_id)
            current = await get_run(db, UUID(previous_id))
            if current.session_id != sid:
                raise ApiError(404, 'continuation_not_found', '续问来源不存在。')
    else:
        identifier = value['suggestion_of']['suggestion_id']
        from app.modules.qa.task_results import frozen_suggestions
        if not any(str(item['id']) == identifier for item in frozen_suggestions(target)):
            raise ApiError(409, 'suggestion_not_available', '该相关问题不存在、未绑定冻结证据或已不可用。')


def v3_context(previous, settings, continuation=None):
    value = {**previous, 'version': 3, 'routing_policy_version': 'foundation_v1',
        'continuation': continuation, 'base_config_hash': base_config_hash(settings), 'path_config_hashes': {}}
    return value


def summary_fact(history_summary):
    """Map the executor view into an audited fact; never into source_catalog."""
    if not history_summary:
        return None
    return HistorySummary(text=history_summary['text'],
        summary_id=UUID(str(history_summary['summary_id'])),
        summary_sha256=history_summary['sha256'],
        covered_rounds=history_summary['covered_rounds'],
        covered_through=(UUID(str(history_summary['covered_through']))
            if history_summary.get('covered_through') else None),
        generation=history_summary['generation'])


SKILL_CATALOG_LIMIT = 20


async def skill_catalog(db, principal_id):
    """Granted, enabled and executable Skills with routing examples, by display name."""
    from app.modules.accounts.models import Account
    from app.modules.capabilities.models import CapabilityEntry
    from app.modules.capabilities.registry import executable, granted
    account = await db.get(Account, principal_id) if principal_id else None
    if account is None:
        return [], False
    entries = list((await db.scalars(select(CapabilityEntry))).all())
    tools = {entry.name: entry for entry in entries if entry.source != 'skill'}
    options = []
    for entry in entries:
        manifest = entry.manifest or {}
        if (entry.source != 'skill' or not manifest.get('routing_examples')
                or not executable(entry, tools)[0] or not await granted(db, account, entry.id)):
            continue
        try:
            options.append(SkillOption(entry_id=entry.id,
                name=(manifest.get('display_name') or entry.name)[:64],
                description=(entry.description or manifest.get('display_name') or entry.name)[:300],
                domain=str(manifest.get('domain') or 'other')[:32], examples=manifest['routing_examples']))
        except ValidationError:
            continue  # A stale or hand-edited manifest never breaks planning.
    options.sort(key=lambda item: (item.name, str(item.entry_id)))
    return options[:SKILL_CATALOG_LIMIT], len(options) > SKILL_CATALOG_LIMIT


async def request_facts(db, run, history, settings, history_summary=None):
    context = run.execution_context
    session = await db.get(QASession, run.session_id)
    original = await db.get(Message, run.user_message_id)
    catalog = {'msg_1': Source(kind='current_message', resource_id=original.id, text=context['question'])}
    for index, pair in enumerate(history, 1):
        catalog[f'hist_u_{index}'] = Source(kind='history_user', resource_id=UUID(pair['user_id']), text=pair['question'])
        catalog[f'hist_a_{index}'] = Source(kind='history_assistant', resource_id=UUID(pair['answer_id']), text=pair['answer'])
    for index, key in enumerate(context['knowledge_base_ids'], 1):
        row = await db.get(KnowledgeBase, UUID(key))
        catalog[f'kb_{index}'] = Source(kind='selected_knowledge_base', resource_id=row.id, label=row.name)
    for index, item in enumerate(context.get('attachment_selections', []), 1):
        catalog[f'att_{index}'] = Source(kind='selected_attachment', resource_id=UUID(item['attachment_id']),
            label=item['filename'], metadata=item)
    continuation = context.get('continuation')
    await validate_continuation(db, run.session_id, continuation)
    if continuation and continuation.get('clarification_of'):
        current_id = continuation['clarification_of']
        for index in range(1, 6):
            target = await db.get(Message, UUID(current_id))
            user = await db.get(Message, target.user_message_id)
            catalog[f'clarify_u_{index}'] = Source(kind='history_user', resource_id=user.id, text=user.content,
                metadata={'clarification_target': (target.result_context or {}).get('clarification'),
                    'run_id': str(target.id)})
            # No partial or failed assistant answer is inserted as successful history.
            prior = (target.execution_context or {}).get('continuation') or {}
            current_id = prior.get('clarification_of')
            if not current_id:
                break
    configured = all((settings.embedding_model_base_url, settings.embedding_model_name,
        settings.embedding_model_api_key, settings.milvus_uri))
    # Compare / reason over evidence; available when either KB retrieval or
    # attachment reading is configured (a two-attachment comparison needs no KB).
    evidence_ready = configured or settings.attachment_enabled
    available = {'text_generation': True, 'kb_retrieval': configured,
        'attachment_read': settings.attachment_enabled, 'full_document_read': settings.attachment_enabled,
        'dimension_compare': evidence_ready, 'evidence_reasoning': evidence_ready}
    capabilities = {key: CapabilityState(status='available' if enabled else 'not_configured')
        for key, enabled in available.items()}
    fingerprints = {'base_config_hash': context['base_config_hash']}
    catalog_options = {}
    if not context.get('skill') and (context.get('skill_suggestion_of') or {}).get('choice') != 'plain':
        options, truncated = await skill_catalog(db, session.principal_id)
        catalog_options = {f'skill_{index}': option for index, option in enumerate(options, 1)}
        if options:
            from app.modules.qa.planning import skill_routing_examples
            fingerprints['skill_catalog_sha256'] = fingerprint(
                [option.model_dump(mode='json') for option in options])
            fingerprints['skill_routing_examples_sha256'] = skill_routing_examples()[1]
        if truncated:
            fingerprints['skill_catalog_truncated'] = 'true'
    stamp = original.created_at
    if stamp.tzinfo is None:
        stamp = stamp.replace(tzinfo=UTC)
    return RequestFacts(run_id=run.id, session_id=run.session_id, principal_id=session.principal_id,
        original_question=context['question'], request_clock=stamp, resource_mode=context['mode'],
        source_catalog=catalog, history=history, history_summary=summary_fact(history_summary),
        continuation=continuation, capabilities=capabilities,
        limits=PlanningLimits(max_tasks=settings.qa_planning_max_tasks, max_depth=settings.qa_planning_max_depth,
            timeout_seconds=settings.qa_planning_timeout_seconds, max_input_bytes=settings.qa_planning_max_input_bytes),
        skill_catalog=catalog_options, config_fingerprints=fingerprints)


def append_revision(existing, facts, plan=None, *, calls=(), error=None):
    value = deepcopy(existing) if existing else {'version': 1, 'facts': facts.model_dump(mode='json'), 'revisions': [], 'calls': []}
    if value.get('version') != 1 or value.get('facts') != facts.model_dump(mode='json'):
        raise ValueError('planning facts cannot be replaced')
    value['calls'].extend(call.model_dump(mode='json') for call in calls)
    if plan is not None:
        revision = plan.model_dump(mode='json', exclude={'calls'})
        revision['revision'] = len(value['revisions']) + 1
        value['revisions'].append(revision)
    if error:
        value['error'] = error
    return value
