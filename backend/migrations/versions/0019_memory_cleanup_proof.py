"""Memory cleanup proof, tombstone barrier index and pre-0019 body scrub.

0018 could leave a deleted item's identity, normalized scope, revision body or
support span readable while the deletion was marked complete.  This migration
adds the cleanup proof column required by the repair, an index for the
owner/topic/attribute resurrection barrier, and scrubs rows that were already
deleted under 0018.

The data scrub is intentionally irreversible: downgrade removes only the schema
additions and never restores redacted user content.  Downgrade refuses while
any cleanup proof exists, so evidence is not silently dropped.
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

revision = '0019_memory_cleanup_proof'
down_revision = '0018_personal_memory'
branch_labels = depends_on = None

JSON_VALUE = JSONB().with_variant(sa.JSON(), 'sqlite')

COMPONENTS = ('revision_text', 'support_quotes', 'derived_projections', 'manifests',
              'source_cache', 'item_identity', 'tombstone_metadata')


def upgrade():
    op.add_column('memory_cleanup_components',
                  sa.Column('proof', JSON_VALUE, nullable=False, server_default=sa.text("'{}'")))
    op.create_index('ix_memory_tombstones_owner_topic_attr', 'memory_tombstones',
                    ['owner_id', 'topic_id', 'attribute_key', 'source_seq_max'])
    bind = op.get_bind()
    if bind.dialect.name != 'postgresql':
        return
    # Scrub identities and bodies of items already deleted before this repair.
    op.execute("""
        UPDATE memory_revisions AS r
        SET value = '{"redacted": true}'::jsonb,
            text_repr = '',
            conditions = '[]'::jsonb,
            redacted = true,
            redacted_at = COALESCE(r.redacted_at, now())
        FROM memory_items AS i
        WHERE r.item_id = i.id AND i.deleted_at IS NOT NULL
    """)
    op.execute("""
        UPDATE memory_revision_supports AS s
        SET span_text = NULL,
            span_start = NULL,
            span_end = NULL,
            quote_redacted = true
        FROM memory_revisions AS r
        JOIN memory_items AS i ON i.id = r.item_id
        WHERE s.revision_id = r.id AND i.deleted_at IS NOT NULL
    """)
    op.execute("""
        UPDATE memory_projections AS p
        SET content = '',
            status = 'invalidated',
            updated_at = now()
        WHERE p.status <> 'invalidated' AND EXISTS (
            SELECT 1 FROM memory_items AS i
            WHERE i.deleted_at IS NOT NULL
              AND i.topic_id = p.topic_id
              AND i.owner_id = p.owner_id)
    """)
    op.execute("""
        UPDATE memory_items AS i
        SET identity_key = '',
            normalized_scope = '{}'::jsonb,
            current_revision_id = NULL,
            enabled = false,
            conflict_pending = false,
            updated_at = now()
        WHERE i.deleted_at IS NOT NULL
    """)
    # Tombstones keep only the non-body reason.  Existing identity hashes stay
    # as the barrier key; no value, quote or condition remains.
    op.execute("""
        UPDATE memory_tombstones
        SET metadata_json = jsonb_build_object(
            'reason', COALESCE(metadata_json->>'reason', 'user_deleted'))
    """)
    # A pending deletion under 0018 may lack the repair's proof-bearing
    # components.  Add missing rows so the worker can finish coverage rather
    # than claiming completion without proof.
    for component in COMPONENTS:
        op.execute(sa.text("""
            INSERT INTO memory_cleanup_components
                (id, deletion_id, component, status, attempts, proof,
                 deadline_at, updated_at)
            SELECT gen_random_uuid(), d.id, :component, 'pending', 0, '{}'::jsonb,
                   COALESCE(d.deadline_at, now()), now()
            FROM memory_deletions AS d
            WHERE d.status <> 'completed'
              AND NOT EXISTS (
                  SELECT 1 FROM memory_cleanup_components AS c
                  WHERE c.deletion_id = d.id AND c.component = :component)
        """).bindparams(component=component))


def downgrade():
    bind = op.get_bind()
    if bind.dialect.name == 'postgresql':
        rows = bind.scalar(sa.text(
            "SELECT (SELECT count(*) FROM memory_items) + "
            "(SELECT count(*) FROM memory_tombstones)"))
        proofs = bind.scalar(sa.text(
            "SELECT count(*) FROM memory_cleanup_components WHERE proof <> '{}'::jsonb"))
        if rows or proofs:
            raise RuntimeError(
                'Refusing to downgrade 0019 while memory rows or cleanup proof '
                'records exist; redacted content is not restored and proof '
                'would be lost.')
    op.drop_index('ix_memory_tombstones_owner_topic_attr', table_name='memory_tombstones')
    op.drop_column('memory_cleanup_components', 'proof')
