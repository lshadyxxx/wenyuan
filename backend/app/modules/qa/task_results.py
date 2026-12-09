"""Application-owned task outcomes; binding-only reviews never become ready."""
from app.modules.qa.planning_contracts import ResultContext, TaskResult


BLOCKED = dict(clarify='needs_clarification', request_source='needs_source',
    report_capability_gap='capability_gap', report_source_conflict='source_conflict',
    report_coverage_gap='coverage_gap', fail='technical_error', suggest_skill='needs_skill_selection')


def skill_suggestion_text(options):
    if len(options) == 1:
        return f'这个问题可以交给「{options[0]["name"]}」处理：{options[0]["description"]}'
    return '这个问题可以交给以下 Skill 处理：' + '；'.join(
        f'「{item["name"]}」：{item["description"]}' for item in options)


def condition_name(name):
    return {'platform_name': 'platform', 'marketplace_name': 'marketplace'}.get(name, name)


def clarification_question(name):
    return {
        'platform': '请确认适用的平台是哪个？',
        'marketplace': '请确认适用的站点或市场是哪里？',
        'gross_margin_optimization_space': '这款新品是否还有可验证的成本优化空间？',
        'supplier_qualification_status': '拟合作供应商是否已完成准入审核？',
        'current_supplier_contract_status': '现有供应商合同是否仍在有效期内？',
        'reserve_type': '请确认需要查询哪一项预留口径？',
    }.get(name, '请补充判断所需的条件：' + name.replace('_', ' ') + '。')


def result_context(plan, *, review=None, coverage=None, task_coverages=None, error=None, completed=False):
    assessments = {item['task_id']: item['status'] for item in (review or {}).get('task_assessments', [])}
    results, targets = [], []
    for task in plan.tasks:
        task_coverage = (task_coverages or {}).get(task.task_id, coverage)
        status = assessments.get(task.task_id)
        outcome = BLOCKED.get(task.next_step)
        limitation = [blocker.message for blocker in task.blockers]
        if task.next_step == 'suggest_skill':
            limitation = [skill_suggestion_text(task.skill_options)]
        failure = error
        if failure:
            outcome = 'technical_error'
        elif outcome is None:
            if task_coverage and not task_coverage.get('model_call_planned', True) and not (
                    completed and status == 'verified' and task_coverage.get('answer_from_verified_review')):
                outcome = 'coverage_gap' if task_coverage.get('task') in ('full_text', 'named_sections', 'comparison') else 'needs_source'
            elif status == 'verified':
                outcome = 'ready'
            elif status == 'pending_semantic_verification':
                outcome = 'technical_error'
                failure = dict(code='semantic_review_unverified', message='出处绑定已校验，语义支持与适用性尚未验证，未授权生成业务结论。')
            elif status in ('needs_source', 'needs_clarification', 'source_conflict', 'unsupported'):
                outcome = status
            elif completed and status == 'not_required':
                outcome = 'ready'
            else:
                outcome = 'capability_gap'
                limitation.append('该执行路径尚未交付，未生成任务结论。')
        if review and review.get('review') and status != 'verified':
            limitation.append('模型复核仅完成出处绑定校验，不代表语义、条件或冲突已获应用确认。')
        if review and review.get('verification') and status == 'unsupported':
            failed = [item for item in review['verification'].get('task_verdicts', [])
                if item['task_id'] == task.task_id]
            reasons = [verdict['reason'] for item in failed for verdict in item['verdicts']
                if verdict['verdict'] != 'entailed']
            if reasons:
                limitation.extend(reasons[:3])
        if failure:
            limitation.append(failure['message'])
        finding = next((item for item in ((review or {}).get('review') or {}).get('tasks', [])
            if item['task_id'] == task.task_id), {})
        claims = [*finding.get('supported_claims', []), *finding.get('condition_updates', []),
            *(claim for conflict in finding.get('conflicts', []) for claim in conflict['alternatives'])]
        keys = list(dict.fromkeys(citation['evidence_key'] for claim in claims for citation in claim['citations']))
        results.append(TaskResult(task_id=task.task_id, outcome=outcome,
            actual_route=task.route, evidence_keys=keys, coverage={**(task_coverage or {}),
                'semantic_verified': status == 'verified',
                'generation_authorized': outcome == 'ready'},
            limitations=limitation, error=failure,
            skill_options=[dict(entry_id=item['entry_id'], name=item['name']) for item in task.skill_options]
                if outcome == 'needs_skill_selection' else [],
            suggested_question=(plan.original_question if len(plan.tasks) == 1 else task.standalone_question)
                if outcome == 'needs_skill_selection' else None))
        if outcome == 'needs_clarification':
            missing = [item.name for item in task.condition_requirements if item.status != 'satisfied']
            if review and review.get('review'):
                finding = next((item for item in review['review']['tasks'] if item['task_id'] == task.task_id), {})
                missing.extend(item['name'] for item in finding.get('unresolved', []))
            targets.append(dict(task_id=task.task_id, target=task.target,
                original_question=plan.original_question,
                missing_conditions=list(dict.fromkeys(condition_name(name) for name in missing))))
    missing_names = [name for item in targets for name in item['missing_conditions']]
    clarification = dict(targets=targets, question=clarification_question(missing_names[0])
        if missing_names else '请说明需要处理的对象或适用条件。') if targets else None
    return ResultContext(task_results=results, clarification=clarification,
        related_questions_status='unavailable' if review and review.get('calls') else 'not_applicable').model_dump(mode='json')


def result_text(context):
    labels = dict(needs_clarification='需要澄清', needs_source='需要补充资料', capability_gap='能力尚未交付',
        source_conflict='资料存在待确认分歧', coverage_gap='资料覆盖不足', unsupported='现有资料不能支持结论',
        technical_error='本轮未能完成证据验证', needs_skill_selection='可用 Skill 处理')
    # A Skill offer is already a readable sentence; it needs no status label.
    lines = ['；'.join(item['limitations']) if item['outcome'] == 'needs_skill_selection' and item['limitations']
        else item['task_id'] + '：' + labels.get(item['outcome'], item['outcome']) +
        ('；' + '；'.join(item['limitations']) if item['limitations'] else '') for item in context['task_results']]
    if context.get('clarification'):
        lines.append(context['clarification']['question'])
    return chr(10).join(lines)


def frozen_suggestions(message):
    import re
    from uuid import UUID
    result, frozen = message.result_context or {}, message.turn_context or {}
    coverage = frozen.get('coverage') or {}
    manifest = (coverage.get('evidence_review') or {}).get('source_manifest_sha256')
    keys = coverage.get('evidence_keys', [])
    if (message.run_state != 'succeeded' or result.get('version') != 1
            or result.get('related_questions_status') != 'ready' or frozen.get('state') != 'frozen'
            or frozen.get('run_id') != str(message.id) or not isinstance(manifest, str)
            or not re.fullmatch('[0-9a-f]{64}', manifest) or not isinstance(keys, list) or not keys):
        return []
    proposals = result.get('related_questions', [])
    if not isinstance(proposals, list):
        return []
    suggestions, seen = [], set()
    for item in proposals[:3]:
        if not isinstance(item, dict):
            continue
        try:
            identifier = str(UUID(item['id']))
        except (KeyError, ValueError, TypeError, AttributeError):
            continue
        evidence = item.get('evidence_keys')
        if (identifier in seen or not isinstance(item.get('question'), str)
                or not item['question'].strip() or len(item['question']) > 4000
                or item.get('source_manifest_sha256') != manifest
                or not isinstance(evidence, list) or not evidence
                or not all(isinstance(key, str) and key in keys for key in evidence)):
            continue
        seen.add(identifier)
        suggestions.append(item)
    return suggestions
