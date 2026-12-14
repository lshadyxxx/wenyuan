import asyncio
from datetime import UTC, datetime
from uuid import uuid4

from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from app.db.base import Base
from app.main import create_app
from app.modules.memory import service
from app.modules.memory.models import MemoryConflict, MemoryItem, MemoryRevision, MemoryTopic


def test_memory_contract():
    paths = create_app().openapi()['paths']
    assert 'get' in paths['/api/v1/memory/overview']
    params = paths['/api/v1/memory/items']['get']['parameters']
    assert any(row['name'] == 'match_status' and not row['required'] for row in params)


def test_overview_and_display_filters(monkeypatch):
    reference = datetime(2026, 12, 1, tzinfo=UTC)
    monkeypatch.setattr(service, 'now', lambda: reference)

    async def check():
        engine = create_async_engine('sqlite+aiosqlite://')
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        async with AsyncSession(engine) as session:
            owner, other = uuid4(), uuid4()
            assert not any((await service.overview(session, owner)).values())
            for status in ('active', 'archived'):
                session.add(MemoryTopic(owner_id=owner, name=status, status=status))

            def add(account, **values):
                item = MemoryItem(id=uuid4(), owner_id=account, attribute_key='style',
                                  identity_key='test', identity_hash=uuid4().hex, **values)
                session.add(item)
                if values.get('conflict_pending'):
                    session.add(MemoryConflict(item_id=item.id, owner_id=account, attribute_key='style'))
                return item

            for _ in range(51):
                add(owner)
            for _ in range(201):
                add(other, conflict_pending=True)
            add(owner, enabled=False)
            add(owner, enabled=False)
            add(owner, enabled=False, conflict_pending=True)
            add(owner, invalidated_at=reference)
            add(owner, deleted_at=reference, enabled=False)
            expired = add(owner, current_revision_id=uuid4())
            session.add(MemoryRevision(id=expired.current_revision_id, item_id=expired.id,
                                       owner_id=owner, revision_no=1, valid_to=reference))
            await session.flush()
            assert await service.overview(session, owner) == dict(total_items=56, active_items=51,
                disabled_items=2, total_topics=2, active_topics=1, pending_conflicts=1)
            assert (await service.overview(session, other))['pending_conflicts'] == 201

            async def read(status=None, match=None, offset=0, limit=100):
                return await service.list_items(session, owner, topic_id=None, status=status,
                                                match_status=match, offset=offset, limit=limit)

            first = await read(limit=50)
            assert len(first['items']) == first['next_offset'] == 50
            assert len((await read(offset=50))['items']) == 6
            assert len((await read('disabled'))['items']) == 3
            assert len((await read('active'))['items']) == 52
            for status, count in [('active', 51), ('disabled', 2), ('conflict', 1), ('deleted', 1)]:
                rows = (await read(status, 'display'))['items']
                assert [row['status'] for row in rows] == [status] * count
        await engine.dispose()

    asyncio.run(check())
