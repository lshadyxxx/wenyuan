"""PM-READ08: offline labeled recall quality evaluation.

The corpus contains near-synonym topics, a shared attribute name in two topics
and a time-changing project status.  It is synthetic and local-only; it does
not substitute for a real-provider or production-corpus evaluation.
"""
import json
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.modules.accounts.models import Account
from app.modules.conversations.models import QASession
from app.modules.memory import repository
from app.modules.memory.compiler import compile_packet
from app.modules.memory.models import MemoryItem, MemoryTopic
from support.generations_postgres import world  # noqa: F401
from support.memory import configure_qa, create_run, direct_apply, enable_memory, op, run_async

CORPUS_PATH = Path(__file__).resolve().parents[1] / 'fixtures' / 'memory_read08_corpus.json'
CORPUS_R2_PATH = Path(__file__).resolve().parents[1] / 'fixtures' / 'memory_read08_corpus_r2.json'


def _admin_id(engine):
    with Session(engine) as db:
        return db.scalar(select(Account.id).where(Account.username == 'testadmin'))


def _seed(engine, settings, owner_id, corpus):
    for topic_index, topic in enumerate(corpus['topics']):
        for index, statement in enumerate(topic['statements']):
            kwargs = {}
            if index == 0:
                kwargs = dict(new_topic_name=topic['name'], explicit_topic=True)
            else:
                kwargs = dict(topic_name=topic['name'])
            result, _, _, _ = direct_apply(engine, settings, owner_id, statement['text'],
                [op(attribute=statement['attribute'], value=statement['value'],
                    scope='topic', quote=statement['quote'],
                    update_kind=statement.get('update_kind', 'new'), **kwargs)],
                source_seq=500_000 + topic_index * 100 + index)
            assert result['applied'] == 1, (statement, result)


def _evaluate(world, owner_id, corpus, cases=None):  # noqa: F811
    client, _, engine, _, settings = world

    async def one(case):
        run_id = create_run(engine, owner_id, question=case['question'])[1]
        async with client.app.state.session_factory() as db:
            session_row = QASession(principal_id=owner_id, title='read08')
            db.add(session_row)
            await db.flush()
            resolved = await repository.resolve_question_topic(
                db, owner_id, session_row, case['question'], None, False)
            packet = await compile_packet(db, settings, owner_id=owner_id, run_id=run_id,
                question=case['question'], topic=resolved['topic'],
                topic_unresolved=resolved['unresolved'])
            await db.commit()
            return packet

    rows = []
    for case in (corpus['cases'] if cases is None else cases):
        packet = run_async(one(case))
        prompt = (packet.prompt_message or {}).get('content') or ''
        refs = packet.refs or []
        rows.append(dict(
            id=case['id'], expected=case['expected'], forbidden=case['forbidden'],
            expected_hit=all(value in prompt for value in case['expected']),
            forbidden_hit=[value for value in case['forbidden'] if value in prompt],
            refs=len(refs), prompt_bytes=len(prompt.encode('utf-8')),
            status=packet.status, reason=packet.reason))
    evaluated = [row for row in rows if row['expected']]
    hits = sum(1 for row in evaluated if row['expected_hit'])
    metrics = dict(
        corpus_version=corpus['version'], cases=len(rows), evaluated=len(evaluated),
        expected_hits=hits, recall=round(hits / max(1, len(evaluated)), 4),
        incorrect_recall_cases=sum(1 for row in rows if row['forbidden_hit']),
        rows=rows)
    return metrics


def test_read08_offline_corpus_recall_and_wrong_recall(world):  # noqa: F811
    client, _, engine, _, settings = world
    configure_qa(settings)
    enable_memory(client)
    owner_id = _admin_id(engine)
    corpus = json.loads(CORPUS_PATH.read_text(encoding='utf-8'))
    _seed(engine, settings, owner_id, corpus)
    metrics = _evaluate(world, owner_id, corpus)
    print('READ08_METRICS=' + json.dumps(metrics, ensure_ascii=False, sort_keys=True))
    assert metrics['evaluated'] == 4
    assert metrics['recall'] >= 0.8, metrics
    assert metrics['incorrect_recall_cases'] == 0, metrics
    ambiguous = next(row for row in metrics['rows'] if row['id'] == 'ambiguous_prefix')
    assert ambiguous['refs'] == 0 and ambiguous['prompt_bytes'] == 0, ambiguous


def test_read08_round2_variants_and_deleted_item_not_recalled(world):  # noqa: F811
    """Round-2 variants: same attribute in near-synonym topics, time change and
    a deleted current item.  This is a small synthetic sample, not a general
    recall-quality claim; LIVE quality remains NOT_RUN."""
    client, _, engine, _, settings = world
    configure_qa(settings)
    enable_memory(client)
    owner_id = _admin_id(engine)
    corpus = json.loads(CORPUS_R2_PATH.read_text(encoding='utf-8'))
    _seed(engine, settings, owner_id, corpus)
    before = _evaluate(world, owner_id, corpus, cases=corpus['cases'][:4])
    with Session(engine) as db:
        item = db.scalar(select(MemoryItem).join(
            MemoryTopic, MemoryTopic.id == MemoryItem.topic_id).where(
            MemoryTopic.name == '远山项目', MemoryItem.attribute_key == 'project.goal',
            MemoryItem.deleted_at.is_(None)))
        assert item is not None
        item_id, version = item.id, item.version
    response = client.delete(
        f'/api/v1/memory/items/{item_id}?expected_version={version}')
    assert response.status_code == 200, response.text
    after = _evaluate(world, owner_id, corpus, cases=corpus['cases'][4:])
    rows = before['rows'] + after['rows']
    evaluated = [row for row in rows if row['expected']]
    metrics = dict(corpus_version=corpus['version'], synthetic=True,
        sample_limitation='5 synthetic cases, 4 evaluated; not a general recall-quality result',
        cases=len(rows), evaluated=len(evaluated),
        expected_hits=sum(1 for row in evaluated if row['expected_hit']),
        recall=round(sum(1 for row in evaluated if row['expected_hit'])
                     / max(1, len(evaluated)), 4),
        incorrect_recall_cases=sum(1 for row in rows if row['forbidden_hit']),
        rows=rows)
    print('READ08_R2_METRICS=' + json.dumps(metrics, ensure_ascii=False, sort_keys=True))
    assert metrics['cases'] == 5
    assert metrics['evaluated'] == 4
    assert metrics['recall'] == 1.0, metrics
    assert metrics['incorrect_recall_cases'] == 0, metrics
    deleted_case = next(row for row in after['rows'] if row['id'] == 'r2_after_delete')
    assert deleted_case['forbidden_hit'] == [] and deleted_case['refs'] == 0, deleted_case
