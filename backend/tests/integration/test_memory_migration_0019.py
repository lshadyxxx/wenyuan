"""Migration 0019: cleanup proof and the pre-0019 deleted-body scrub.

The upgrade must work from real 0018 rows, not only from an empty schema.  The
downgrade is a schema boundary only: it refuses while user memory rows exist
because the scrub is intentionally irreversible.
"""
import json
import os
from datetime import UTC, datetime, timedelta
from pathlib import Path
import subprocess
import sys
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.modules.accounts.models import Account
from app.modules.conversations.models import Message, QASession
from app.modules.memory import policy
from app.modules.memory.models import (
    MemoryDeletion,
    MemoryItem,
    MemoryProjection,
    MemoryRevision,
    MemoryRevisionSupport,
    MemorySource,
    MemoryTombstone,
    MemoryTopic,
)

BACKEND = Path(__file__).resolve().parents[2]


@pytest.fixture
def database():
    if os.environ.get('WENYUAN_TEST_POSTGRES') != '1':
        pytest.skip('Set WENYUAN_TEST_POSTGRES=1 for isolated PostgreSQL migrations')
    base = Settings()
    admin = create_engine(base.database_url)
    schema = 'memory_migration_' + uuid4().hex
    with admin.begin() as conn:
        conn.execute(text(f'CREATE SCHEMA {schema}'))
    url = make_url(base.database_url).update_query_dict(
        {'options': f'-csearch_path={schema}'}).render_as_string(hide_password=False)
    engine = create_engine(url)
    try:
        yield url, engine
    finally:
        engine.dispose()
        with admin.begin() as conn:
            conn.execute(text(f'DROP SCHEMA {schema} CASCADE'))
        admin.dispose()


def migrate(url, *args, ok=True):
    result = subprocess.run(
        [sys.executable, '-m', 'alembic', *args], cwd=BACKEND,
        env={**os.environ, 'DATABASE_URL': url},
        capture_output=True, text=True, timeout=120)
    assert (result.returncode == 0) == ok, result.stderr
    return result


def seed_0018(engine):
    now = datetime.now(UTC)
    with Session(engine) as db, db.begin():
        owner = Account(username='migration-owner', password_hash='not-used',
                        role='member', enabled=True, must_change_password=False)
        db.add(owner)
        db.flush()
        session = QASession(principal_id=owner.id, title='迁移夹具')
        db.add(session)
        db.flush()
        source_message = Message(session_id=session.id, request_id=uuid4(),
                                 role='user', content='我的旧住址是杭州。')
        db.add(source_message)
        db.flush()
        topic = MemoryTopic(owner_id=owner.id, name='迁移主题', status='active')
        db.add(topic)
        db.flush()
        source = MemorySource(owner_id=owner.id, message_id=source_message.id,
            message_content_hash='a' * 64, message_created_at=now,
            source_seq=7, consent_generation=1, status='eligible')
        db.add(source)
        db.flush()
        deletion = MemoryDeletion(owner_id=owner.id, target_kind='item',
            target_id=uuid4(), status='pending', deadline_at=now + timedelta(hours=24))
        db.add(deletion)
        db.flush()
        item = MemoryItem(owner_id=owner.id, topic_id=topic.id,
            attribute_key='profile.location', identity_key='concept:profile.location',
            identity_hash='b' * 64, normalized_scope={'condition': '旧地址'},
            enabled=False, deleted_at=now, deletion_id=deletion.id)
        db.add(item)
        db.flush()
        revision = MemoryRevision(item_id=item.id, owner_id=owner.id, revision_no=1,
            value={'text': '杭州市西湖区'}, text_repr='杭州市西湖区',
            conditions=[{'season': '冬季'}], status='current')
        db.add(revision)
        db.flush()
        item.current_revision_id = revision.id
        support = MemoryRevisionSupport(revision_id=revision.id, source_id=source.id,
            source_seq=source.source_seq, span_start=0, span_end=8,
            span_text='我的旧住址是杭州')
        db.add(support)
        # 0018 lacks the 0020 claim_spans column, so this pre-upgrade row is
        # seeded with the historical 0018 shape rather than the current ORM.
        tombstone_id = uuid4()
        db.execute(text("""
            INSERT INTO memory_tombstones
                (id, owner_id, item_id, topic_id, attribute_key, identity_hash,
                 source_seq_max, deletion_id, metadata_json, created_at)
            VALUES (:id, :owner, :item, :topic, 'profile.location', :identity,
                    7, :deletion, :metadata, :now)
        """), {'id': tombstone_id, 'owner': owner.id, 'item': item.id,
               'topic': topic.id, 'identity': 'b' * 64, 'deletion': deletion.id,
               'metadata': json.dumps({'reason': 'user_deleted', 'value': '杭州市西湖区',
                                       'condition': '冬季'}), 'now': now})
        live = MemoryItem(owner_id=owner.id, topic_id=topic.id,
            attribute_key='profile.name', identity_key='self',
            identity_hash='c' * 64, assertion_kind='fact',
            normalized_scope={'conditions': [], 'valid_from': None, 'valid_to': None},
            enabled=True)
        db.add(live)
        db.flush()
        live_revision = MemoryRevision(item_id=live.id, owner_id=owner.id, revision_no=1,
            value={'text': '林舟'}, text_repr='林舟', conditions=[], status='current')
        db.add(live_revision)
        db.flush()
        live.current_revision_id = live_revision.id
        db.add(MemoryRevisionSupport(revision_id=live_revision.id, source_id=source.id,
            source_seq=source.source_seq, span_start=0, span_end=2, span_text='林舟'))
        # A second legacy candidate in the same concept scope must not be
        # merged or rekeyed by the migration.
        collision = MemoryItem(owner_id=owner.id, topic_id=topic.id,
            attribute_key='profile.timezone', identity_key='self',
            identity_hash='d' * 64, assertion_kind='fact',
            normalized_scope={'conditions': [], 'valid_from': None, 'valid_to': None},
            enabled=True)
        db.add(collision)
        collision_two = MemoryItem(owner_id=owner.id, topic_id=topic.id,
            attribute_key='profile.timezone', identity_key='project',
            identity_hash='e' * 64, assertion_kind='fact',
            normalized_scope={'conditions': [], 'valid_from': None, 'valid_to': None},
            enabled=True)
        db.add(collision_two)
        custom = MemoryItem(owner_id=owner.id, topic_id=topic.id,
            attribute_key='preference.coffee', identity_key='self',
            identity_hash='f' * 64, assertion_kind='fact',
            normalized_scope={'conditions': [{'season': '冬季'}],
                              'valid_from': '2026-01-01T00:00:00+00:00',
                              'valid_to': None},
            enabled=True)
        db.add(custom)
        event = MemoryItem(owner_id=owner.id, topic_id=topic.id,
            attribute_key='event.occurred', identity_key='event:7:deadbeef',
            identity_hash='1' * 64, assertion_kind='event',
            normalized_scope={'conditions': [], 'valid_from': None, 'valid_to': None},
            enabled=True)
        db.add(event)
        # Legacy occurrence rows can carry assertion_kind='fact' while still
        # using the occurrence-scoped identity.  Migration must not rekey them
        # as single-valued concepts.
        experience = MemoryItem(owner_id=owner.id, topic_id=topic.id,
            attribute_key='experience.method', identity_key='experience:deadbeef',
            identity_hash='2' * 64, assertion_kind='fact',
            normalized_scope={'conditions': [], 'valid_from': None, 'valid_to': None},
            enabled=True)
        db.add(experience)
        db.flush()
        db.add(MemoryProjection(owner_id=owner.id, topic_id=topic.id,
            kind='topic_summary', status='active', revision_ids=[str(revision.id)],
            content='用户住在杭州市西湖区。'))
        db.flush()
        db.execute(text("""
            INSERT INTO memory_cleanup_components
                (id, deletion_id, component, status, attempts, deadline_at, updated_at)
            VALUES (:id, :deletion, 'revision_text', 'completed', 1, :deadline, :now)
        """), {'id': uuid4(), 'deletion': deletion.id,
               'deadline': now + timedelta(hours=24), 'now': now})
        return dict(owner=owner.id, item=item.id, revision=revision.id,
                    source=source.id, tombstone=tombstone_id, deletion=deletion.id,
                    topic=topic.id, live=live.id, collision=collision.id,
                    collision_two=collision_two.id, live_revision=live_revision.id,
                    custom=custom.id, event=event.id, experience=experience.id)


def test_empty_0018_to_head_roundtrip(database):
    url, engine = database
    migrate(url, 'upgrade', '0018_personal_memory')
    migrate(url, 'upgrade', 'head')
    inspector = inspect(engine)
    columns = {column['name'] for column in inspector.get_columns('memory_cleanup_components')}
    assert 'proof' in columns
    indexes = {row['name'] for row in inspector.get_indexes('memory_tombstones')}
    assert 'ix_memory_tombstones_owner_topic_attr' in indexes
    migrate(url, 'downgrade', '0018_personal_memory')
    assert 'proof' not in {column['name'] for column in
                           inspect(engine).get_columns('memory_cleanup_components')}
    migrate(url, 'upgrade', 'head')
    with engine.connect() as conn:
        assert conn.scalar(text('SELECT version_num FROM alembic_version')) == \
            '0020_memory_claim_spans'


def test_live_0019_data_upgrades_with_claim_spans_and_identity(database):
    url, engine = database
    migrate(url, 'upgrade', '0019_memory_cleanup_proof')
    now = datetime.now(UTC)
    with Session(engine) as db, db.begin():
        owner = Account(username='migration-0019', password_hash='not-used',
                        role='member', enabled=True, must_change_password=False)
        db.add(owner)
        db.flush()
        session = QASession(principal_id=owner.id, title='0019 夹具')
        db.add(session)
        db.flush()
        message = Message(session_id=session.id, request_id=uuid4(),
                          role='user', content='我的常用语言是中文。')
        db.add(message)
        db.flush()
        source = MemorySource(owner_id=owner.id, message_id=message.id,
            message_content_hash='2' * 64, message_created_at=now,
            source_seq=11, consent_generation=1, status='eligible')
        db.add(source)
        db.flush()
        item = MemoryItem(owner_id=owner.id, topic_id=None,
            attribute_key='profile.language', identity_key='self',
            identity_hash='3' * 64, assertion_kind='fact',
            normalized_scope={'conditions': [], 'valid_from': None, 'valid_to': None},
            enabled=True)
        db.add(item)
        db.flush()
        revision = MemoryRevision(item_id=item.id, owner_id=owner.id, revision_no=1,
            value={'text': '中文'}, text_repr='中文', conditions=[], status='current')
        db.add(revision)
        db.flush()
        item.current_revision_id = revision.id
        db.add(MemoryRevisionSupport(revision_id=revision.id, source_id=source.id,
            source_seq=source.source_seq, span_start=4, span_end=9,
            span_text='常用语言是中文'))
        deletion = MemoryDeletion(owner_id=owner.id, target_kind='item',
            target_id=uuid4(), status='pending', deadline_at=now + timedelta(hours=24))
        db.add(deletion)
        db.flush()
        deleted_item = MemoryItem(owner_id=owner.id, topic_id=None,
            attribute_key='profile.address', identity_key='self',
            identity_hash='4' * 64, assertion_kind='fact',
            normalized_scope={'conditions': [], 'valid_from': None, 'valid_to': None},
            enabled=False, deleted_at=now, deletion_id=deletion.id)
        db.add(deleted_item)
        db.flush()
        deleted_revision = MemoryRevision(item_id=deleted_item.id, owner_id=owner.id,
            revision_no=1, value={'redacted': True}, text_repr='', conditions=[],
            redacted=True, status='superseded')
        db.add(deleted_revision)
        db.flush()
        db.add(MemoryRevisionSupport(revision_id=deleted_revision.id, source_id=source.id,
            source_seq=source.source_seq, span_start=20, span_end=24,
            span_text=None, quote_redacted=True))
        tombstone_id = uuid4()
        db.execute(text("""
            INSERT INTO memory_tombstones
                (id, owner_id, item_id, topic_id, attribute_key, identity_hash,
                 source_seq_max, deletion_id, metadata_json, created_at)
            VALUES (:id, :owner, :item, NULL, 'profile.address', :identity,
                    11, :deletion, :metadata, :now)
        """), {'id': tombstone_id, 'owner': owner.id, 'item': deleted_item.id,
               'identity': '4' * 64, 'deletion': deletion.id,
               'metadata': json.dumps({'reason': 'user_deleted'}), 'now': now})
        ids = dict(owner=owner.id, source=source.id, item=item.id,
                   tombstone=tombstone_id)
    migrate(url, 'upgrade', 'head')
    with engine.connect() as conn:
        assert 'claim_spans' in {column['name'] for column in
                                 inspect(engine).get_columns('memory_tombstones')}
        item_row = conn.execute(text("""
            SELECT identity_key FROM memory_items WHERE id = :id
        """), {'id': ids['item']}).mappings().one()
        assert item_row['identity_key'] == 'concept:profile.language'
        tombstone = conn.execute(text("""
            SELECT claim_spans FROM memory_tombstones WHERE id = :id
        """), {'id': ids['tombstone']}).mappings().one()
        assert tombstone['claim_spans'] == [{
            'source_id': str(ids['source']), 'source_seq': 11,
            'span_start': 20, 'span_end': 24}]


def test_0019_completed_cleanup_upgrades_with_unknown_boundary(database):
    """A completed 0019 cleanup leaves no source coordinates to backfill.

    0020 must then store the empty list as "unknown", not as a positive claim
    that nothing was deleted.  The unrelated live item keeps its support; the
    tombstone keeps only the non-body reason.
    """
    url, engine = database
    migrate(url, 'upgrade', '0019_memory_cleanup_proof')
    now = datetime.now(UTC)
    content = '我叫林舟。项目决定采用 Rust。'
    with Session(engine) as db, db.begin():
        owner = Account(username='migration-cleanup', password_hash='not-used',
                        role='member', enabled=True, must_change_password=False)
        db.add(owner)
        db.flush()
        session = QASession(principal_id=owner.id, title='0019 清理后夹具')
        db.add(session)
        db.flush()
        message = Message(session_id=session.id, request_id=uuid4(), role='user',
                          content=content)
        db.add(message)
        db.flush()
        source = MemorySource(owner_id=owner.id, message_id=message.id,
            message_content_hash='5' * 64, message_created_at=now,
            source_seq=100, consent_generation=1, status='eligible')
        db.add(source)
        db.flush()
        live = MemoryItem(owner_id=owner.id, topic_id=None,
            attribute_key='project.decision', identity_key='concept:project.decision',
            identity_hash='6' * 64, assertion_kind='decision',
            normalized_scope={'conditions': [], 'valid_from': None, 'valid_to': None},
            enabled=True)
        db.add(live)
        db.flush()
        live_revision = MemoryRevision(item_id=live.id, owner_id=owner.id, revision_no=1,
            value={'text': '采用 Rust'}, text_repr='采用 Rust', conditions=[],
            status='current', source_seq_max=100)
        db.add(live_revision)
        db.flush()
        live.current_revision_id = live_revision.id
        db.add(MemoryRevisionSupport(revision_id=live_revision.id, source_id=source.id,
            source_seq=100, span_start=6, span_end=17, span_text='项目决定采用 Rust'))
        deletion = MemoryDeletion(owner_id=owner.id, target_kind='item',
            target_id=uuid4(), status='completed', deadline_at=now + timedelta(hours=24),
            completed_at=now)
        db.add(deletion)
        db.flush()
        cleaned = MemoryItem(owner_id=owner.id, topic_id=None,
            attribute_key='profile.name', identity_key='', identity_hash='7' * 64,
            assertion_kind='fact', normalized_scope={}, enabled=False,
            deleted_at=now, deletion_id=deletion.id)
        db.add(cleaned)
        db.flush()
        cleaned_revision = MemoryRevision(item_id=cleaned.id, owner_id=owner.id,
            revision_no=1, value={'redacted': True}, text_repr='', conditions=[],
            redacted=True, status='superseded', source_seq_max=100)
        db.add(cleaned_revision)
        db.flush()
        # 0019's source_cache component deleted the support row.  There is no
        # source_id, span or body left except the non-body tombstone boundary.
        tombstone_id = uuid4()
        db.execute(text("""
            INSERT INTO memory_tombstones
                (id, owner_id, item_id, topic_id, attribute_key, identity_hash,
                 source_seq_max, deletion_id, metadata_json, created_at)
            VALUES (:id, :owner, :item, NULL, 'profile.name', :identity,
                    100, :deletion, :metadata, :now)
        """), {'id': tombstone_id, 'owner': owner.id, 'item': cleaned.id,
               'identity': '7' * 64, 'deletion': deletion.id,
               'metadata': json.dumps({'reason': 'user_deleted'}), 'now': now})
        ids = dict(owner=owner.id, source=source.id, live=live.id,
                   live_revision=live_revision.id, cleaned=cleaned.id,
                   tombstone=tombstone_id, deletion=deletion.id)
    migrate(url, 'upgrade', 'head')
    with engine.connect() as conn:
        tombstone = conn.execute(text("""
            SELECT claim_spans, metadata_json, source_seq_max
            FROM memory_tombstones WHERE id = :id
        """), {'id': ids['tombstone']}).mappings().one()
        assert tombstone['claim_spans'] == []
        assert tombstone['metadata_json'] == {'reason': 'user_deleted'}
        assert tombstone['source_seq_max'] == 100
        live_support = conn.execute(text("""
            SELECT count(*) FROM memory_revision_supports WHERE revision_id = :id
        """), {'id': ids['live_revision']}).scalar()
        assert live_support == 1
        cleaned_support = conn.execute(text("""
            SELECT count(*) FROM memory_revision_supports s
            JOIN memory_revisions r ON r.id = s.revision_id
            WHERE r.item_id = :id
        """), {'id': ids['cleaned']}).scalar()
        assert cleaned_support == 0


def test_existing_0018_deleted_rows_are_scrubbed_and_cleanup_is_rearmed(database):
    url, engine = database
    migrate(url, 'upgrade', '0018_personal_memory')
    ids = seed_0018(engine)
    migrate(url, 'upgrade', 'head')

    with engine.connect() as conn:
        item = conn.execute(text("""
            SELECT identity_key, normalized_scope, current_revision_id, enabled
            FROM memory_items WHERE id = :id
        """), {'id': ids['item']}).mappings().one()
        assert item['identity_key'] == ''
        assert item['normalized_scope'] == {}
        assert item['current_revision_id'] is None
        assert item['enabled'] is False

        revision = conn.execute(text("""
            SELECT value, text_repr, conditions, redacted FROM memory_revisions
            WHERE id = :id
        """), {'id': ids['revision']}).mappings().one()
        assert revision['value'] == {'redacted': True}
        assert revision['text_repr'] == ''
        assert revision['conditions'] == []
        assert revision['redacted'] is True

        support = conn.execute(text("""
            SELECT span_text, span_start, span_end, quote_redacted
            FROM memory_revision_supports WHERE revision_id = :id
        """), {'id': ids['revision']}).mappings().one()
        assert support['span_text'] is None
        assert support['span_start'] is None
        assert support['span_end'] is None
        assert support['quote_redacted'] is True

        tombstone = conn.execute(text("""
            SELECT metadata_json, claim_spans FROM memory_tombstones WHERE id = :id
        """), {'id': ids['tombstone']}).mappings().one()
        assert tombstone['metadata_json'] == {'reason': 'user_deleted'}
        assert tombstone['claim_spans'] == [{
            'source_id': str(ids['source']), 'source_seq': 7,
            'span_start': None, 'span_end': None}]

        rekeyed = conn.execute(text("""
            SELECT identity_key, identity_hash FROM memory_items WHERE id = :id
        """), {'id': ids['live']}).mappings().one()
        signature = policy.scope_signature([], None, None)
        assert rekeyed['identity_key'] == 'concept:profile.name'
        assert rekeyed['identity_hash'] == policy.identity_hash(
            ids['owner'], ids['topic'], 'profile.name', 'concept:profile.name', signature)

        collisions = conn.execute(text("""
            SELECT identity_key FROM memory_items
            WHERE id IN (:first, :second) ORDER BY identity_key
        """), {'first': ids['collision'], 'second': ids['collision_two']}).scalars().all()
        assert collisions == ['project', 'self']

        custom = conn.execute(text("""
            SELECT identity_key, identity_hash FROM memory_items WHERE id = :id
        """), {'id': ids['custom']}).mappings().one()
        custom_signature = policy.scope_signature(
            [{'season': '冬季'}], datetime.fromisoformat('2026-01-01T00:00:00+00:00'), None)
        assert custom['identity_key'] == 'concept:preference.coffee'
        assert custom['identity_hash'] == policy.identity_hash(
            ids['owner'], ids['topic'], 'preference.coffee',
            'concept:preference.coffee', custom_signature)

        event = conn.execute(text("""
            SELECT identity_key FROM memory_items WHERE id = :id
        """), {'id': ids['event']}).mappings().one()
        assert event['identity_key'] == 'event:7:deadbeef'

        experience = conn.execute(text("""
            SELECT identity_key, identity_hash FROM memory_items WHERE id = :id
        """), {'id': ids['experience']}).mappings().one()
        assert experience['identity_key'] == 'experience:deadbeef'
        assert experience['identity_hash'] == '2' * 64

        projection = conn.execute(text("""
            SELECT content, status FROM memory_projections WHERE topic_id = :id
        """), {'id': ids['topic']}).mappings().one()
        assert projection['content'] == ''
        assert projection['status'] == 'invalidated'

        components = conn.execute(text("""
            SELECT component, proof FROM memory_cleanup_components
            WHERE deletion_id = :id ORDER BY component
        """), {'id': ids['deletion']}).mappings().all()
        assert [row['component'] for row in components] == sorted([
            'revision_text', 'support_quotes', 'derived_projections', 'manifests',
            'source_cache', 'item_identity', 'tombstone_metadata'])
        assert all(row['proof'] == {} for row in components)

    refused = migrate(url, 'downgrade', '0018_personal_memory', ok=False)
    assert 'Refusing to downgrade 0019' in refused.stderr
