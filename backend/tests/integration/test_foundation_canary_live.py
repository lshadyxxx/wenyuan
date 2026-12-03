"""Opt-in local canary: foundation_v1 routing with the configured real provider.

Skipped unless WENYUAN_LIVE_CANARY=1 and the root configuration selects
foundation_v1 + bounded admission. Retrieval is a controlled fake over a real
chunk row; planning, evidence review, semantic verification and answer streaming
use the configured provider. The run outcome is recorded, not asserted to be
authorized: this is an observation, not a semantic-quality acceptance.
"""
import asyncio
import json
import os
from pathlib import Path
from uuid import UUID

import pytest
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.integrations.models.chat import Models
from app.modules.conversations.models import Message
from support.indexing import world  # noqa: F401 - pytest fixture
from support.qa import ready, create_question, execute

ROOT = Path(__file__).resolve().parents[3]
OUT = ROOT / 'docs/validation/foundation-v1-hardening-20261103/checks/live-canary.json'


def budget_reports(value):
    found = []
    if isinstance(value, dict):
        if {'admission', 'count', 'status'} <= set(value):
            found.append({key: value.get(key) for key in (
                'purpose', 'admission', 'status', 'exact', 'method', 'count',
                'total_reserved', 'context_limit')})
        for child in value.values():
            found.extend(budget_reports(child))
    elif isinstance(value, list):
        for child in value:
            found.extend(budget_reports(child))
    unique = []
    for row in found:
        if row not in unique:
            unique.append(row)
    return unique


class CanaryModels(Models):
    """Real planning/review/verify/answer calls; retrieval stays controlled."""

    async def embed(self, query):
        return [1.0] + [0.0] * 1023


def test_foundation_v1_live_canary(world, tmp_path):
    if os.environ.get('WENYUAN_LIVE_CANARY') != '1':
        pytest.skip('Set WENYUAN_LIVE_CANARY=1 to call the configured real provider')
    root = Settings()
    if root.qa_routing_policy != 'foundation_v1' or root.qa_chat_budget_admission != 'bounded':
        pytest.skip('root configuration is not foundation_v1 + bounded')
    _, _, _, search = ready(world, tmp_path)
    settings = world[4]
    for name, value in root.model_dump().items():
        if name.startswith(('qa_', 'chat_model_')):
            setattr(settings, name, value)
    settings.qa_executor_enabled = True
    models = CanaryModels(settings)
    sid, _, response = create_question(world, question='退货需要什么？')
    rid = response.json()['assistant_message']['id']
    try:
        asyncio.run(execute(world, rid, models, search))
    finally:
        asyncio.run(models.close())
    run = world[0].get(f'/api/v1/runs/{rid}').json()
    with Session(world[2]) as db:
        stored = db.get(Message, UUID(rid))
        planning, diagnostics = stored.planning_context or {}, stored.diagnostics or {}
    body = world[0].get(f'/api/v1/runs/{rid}/events').text
    events = [json.loads(line[6:]) for line in body.splitlines() if line.startswith('data: ')]
    payload = dict(
        date='2026-11-03',
        routing_policy=settings.qa_routing_policy,
        admission=settings.qa_chat_budget_admission,
        model=settings.chat_model_name,
        endpoint=settings.chat_model_base_url,
        session_id=sid,
        run_id=rid,
        run_state=run['run_state'],
        content_chars=len(run.get('content') or ''),
        references=len(run.get('source_references') or []),
        knowledge_references=len(run.get('knowledge_references') or []),
        task_results=run.get('result_context', {}).get('task_results'),
        coverage=run.get('turn_context', {}).get('coverage'),
        stages=[row['data'].get('stage') for row in events if row['data'].get('stage')],
        seqs=[row['seq'] for row in events],
        event_count=len(events),
        budgets=budget_reports(planning) + budget_reports(diagnostics),
        planning_calls=len(planning.get('calls') or []),
        review_status=(planning.get('evidence_review') or {}).get('status'),
    )
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    assert run['run_state'] in {'succeeded', 'failed'}
    assert payload['seqs'] == list(range(1, len(payload['seqs']) + 1)), 'SSE sequence must be contiguous'
    assert payload['event_count'] > 0
