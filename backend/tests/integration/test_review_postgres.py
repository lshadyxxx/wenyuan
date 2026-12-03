"""Step 05 races and migration, isolated from user data and external providers."""
from concurrent.futures import ThreadPoolExecutor
from uuid import UUID
from sqlalchemy import select
from sqlalchemy.orm import Session
from app.modules.chunks.models import Chunk, ChunkConfirmation, ChunkRevision
from support.generations_postgres import world
from support.chat35_migration_baseline import migration_baseline
from support.review import reviewed, save, check, confirmation


def test_simultaneous_review_edits_do_not_overwrite(world):
    _, _, chunk = reviewed(world)
    with ThreadPoolExecutor(max_workers=2) as pool:
        responses = list(pool.map(lambda content: save(world, chunk, content),
            ['第一位审核者提交的正文，版本不得被其他窗口覆盖。', '第二位审核者提交的正文，版本不得被其他窗口覆盖。']))
    assert sorted(response.status_code for response in responses) == [200, 409]
    winner = next(response.json()['chunk'] for response in responses if response.status_code == 200)
    assert world[0].get('/api/v1/chunks/' + chunk['id']).json()['content'] == winner['content']
    with Session(world[2]) as session:
        assert len(session.scalars(select(ChunkRevision).where(ChunkRevision.chunk_id == UUID(chunk['id']))).all()) == 2


def test_concurrent_confirmation_is_idempotent_and_toggle_independent(world):
    _, _, chunk = reviewed(world)
    row = check(world, chunk)
    url = '/api/v1/chunks/' + chunk['id']
    with ThreadPoolExecutor(max_workers=3) as pool:
        confirms = [pool.submit(world[0].post, url + '/confirm', json=confirmation(row, True)) for _ in range(2)]
        toggle = pool.submit(world[0].patch, url + '/enabled', json={'enabled': False, 'expected_toggle_version': 1})
        values = [item.result(timeout=20) for item in confirms]
        assert [item.status_code for item in values] == [200, 200]
        assert values[0].json()['confirmation_id'] == values[1].json()['confirmation_id']
        assert toggle.result(timeout=20).status_code == 200
    current = world[0].get(url).json()
    assert not current['enabled'] and current['confirmed_revision_id'] == chunk['revision_id']
    assert current['active_revision_id'] is None and not current['searchable']
    with Session(world[2]) as session:
        assert len(session.scalars(select(ChunkConfirmation)).all()) == 1


def test_deleted_document_cannot_be_confirmed_by_delayed_request(world):
    doc, _, chunk = reviewed(world)
    row = check(world, chunk)
    assert world[0].delete('/api/v1/documents/' + doc['id']).status_code == 204
    with ThreadPoolExecutor(max_workers=2) as pool:
        responses = list(pool.map(lambda _: world[0].post('/api/v1/chunks/' + chunk['id'] + '/confirm', json=confirmation(row, True)), range(2)))
    assert [r.status_code for r in responses] == [404, 404]
    with Session(world[2]) as session:
        assert session.scalar(select(ChunkConfirmation)) is None


def test_review_migration_preserves_existing_drafts_and_pointers(migration_baseline):
    old = migration_baseline('0006_resource_lifecycle', enabled=False, confirmed=True, active=True)
    old.upgrade_preserving_records()
    with old.client() as client:
        response = client.get('/api/v1/chunks/' + str(old.ids['child']))
        assert response.status_code == 200, response.text
        current = response.json()
        assert current['revision_id'] == current['confirmed_revision_id'] == current['active_revision_id'] == str(old.ids['child_revision'])
        assert current['edit_version'] == 1 and current['toggle_version'] == 1 and current['confirmation_version'] == 0
        assert current['content'] == '退货规则：商品签收后七天内可申请退货。'
        assert not current['enabled'] and not current['searchable']
