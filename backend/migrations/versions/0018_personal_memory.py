"""Personal long-term memory: private subjects, topics, versions, jobs, cleanup.

Revision bodies are owned by PostgreSQL; the migration is additive and old
rows remain readable without memory fields.  Downgrade refuses while records
exist because silently discarding user memory is not a safe rollback.
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

revision = '0018_personal_memory'
down_revision = '0017_conversation_summaries'
branch_labels = depends_on = None

JSON_VALUE = JSONB().with_variant(sa.JSON(), 'sqlite')


def _timestamps():
    return [
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
    ]


def upgrade():
    op.add_column('sessions', sa.Column('memory_topic_id', sa.Uuid(), nullable=True))
    op.create_index('ix_sessions_memory_topic', 'sessions', ['memory_topic_id'])

    op.create_table(
        'memory_subjects',
        sa.Column('owner_id', sa.Uuid(), sa.ForeignKey('accounts.id'), primary_key=True),
        sa.Column('workspace_id', sa.Uuid(), nullable=False),
        sa.Column('enabled', sa.Boolean(), nullable=False, server_default=sa.text('false')),
        sa.Column('consent_generation', sa.Integer(), nullable=False, server_default='0'),
        sa.Column('revocation_epoch', sa.Integer(), nullable=False, server_default='0'),
        *_timestamps(),
    )
    op.create_table(
        'memory_topics',
        sa.Column('id', sa.Uuid(), primary_key=True),
        sa.Column('owner_id', sa.Uuid(), sa.ForeignKey('accounts.id'), nullable=False),
        sa.Column('workspace_id', sa.Uuid(), nullable=False),
        sa.Column('name', sa.String(length=80), nullable=False),
        sa.Column('aliases', JSON_VALUE, nullable=False),
        sa.Column('status', sa.String(length=16), nullable=False, server_default='active'),
        sa.Column('version', sa.Integer(), nullable=False, server_default='1'),
        *_timestamps(),
        sa.Column('archived_at', sa.DateTime(timezone=True)),
        sa.Column('deleted_at', sa.DateTime(timezone=True)),
        sa.UniqueConstraint('owner_id', 'name', name='ux_memory_topics_owner_name'),
    )
    op.create_index('ix_memory_topics_owner_status', 'memory_topics', ['owner_id', 'status', 'updated_at'])
    op.create_table(
        'memory_sources',
        sa.Column('id', sa.Uuid(), primary_key=True),
        sa.Column('owner_id', sa.Uuid(), sa.ForeignKey('accounts.id'), nullable=False),
        sa.Column('workspace_id', sa.Uuid(), nullable=False),
        sa.Column('message_id', sa.Uuid(), sa.ForeignKey('messages.id'), nullable=False),
        sa.Column('message_content_hash', sa.String(length=64), nullable=False),
        sa.Column('message_created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('source_seq', sa.BigInteger(), nullable=False),
        sa.Column('consent_generation', sa.Integer(), nullable=False),
        sa.Column('status', sa.String(length=16), nullable=False, server_default='eligible'),
        sa.Column('revoked_at', sa.DateTime(timezone=True)),
        sa.Column('revoke_reason', sa.String(length=64)),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint('message_id', name='ux_memory_sources_message'),
    )
    op.create_index('ix_memory_sources_owner_status_seq', 'memory_sources',
                    ['owner_id', 'status', 'source_seq'])
    op.create_table(
        'memory_attribute_definitions',
        sa.Column('id', sa.Uuid(), primary_key=True),
        sa.Column('canonical_key', sa.String(length=120), nullable=False, unique=True),
        sa.Column('display_name', sa.String(length=120), nullable=False),
        sa.Column('value_type', sa.String(length=24), nullable=False, server_default='text'),
        sa.Column('cardinality', sa.String(length=16), nullable=False, server_default='single'),
        sa.Column('scope_kind', sa.String(length=16), nullable=False, server_default='any'),
        sa.Column('update_policy', sa.String(length=24), nullable=False, server_default='correct'),
        sa.Column('schema_version', sa.Integer(), nullable=False, server_default='1'),
        sa.Column('extension', sa.Boolean(), nullable=False, server_default=sa.text('false')),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    )
    op.create_table(
        'memory_items',
        sa.Column('id', sa.Uuid(), primary_key=True),
        sa.Column('owner_id', sa.Uuid(), sa.ForeignKey('accounts.id'), nullable=False),
        sa.Column('workspace_id', sa.Uuid(), nullable=False),
        sa.Column('topic_id', sa.Uuid(), sa.ForeignKey('memory_topics.id')),
        sa.Column('attribute_key', sa.String(length=120), nullable=False),
        sa.Column('identity_key', sa.String(length=200), nullable=False),
        sa.Column('identity_hash', sa.String(length=64), nullable=False),
        sa.Column('assertion_kind', sa.String(length=24), nullable=False, server_default='fact'),
        sa.Column('normalized_scope', JSON_VALUE, nullable=False),
        sa.Column('current_revision_id', sa.Uuid()),
        sa.Column('enabled', sa.Boolean(), nullable=False, server_default=sa.text('true')),
        sa.Column('conflict_pending', sa.Boolean(), nullable=False, server_default=sa.text('false')),
        sa.Column('invalidated_at', sa.DateTime(timezone=True)),
        sa.Column('invalidation_reason', sa.String(length=64)),
        sa.Column('version', sa.Integer(), nullable=False, server_default='1'),
        *_timestamps(),
        sa.Column('deleted_at', sa.DateTime(timezone=True)),
        sa.Column('deletion_id', sa.Uuid()),
    )
    op.create_index('ux_memory_items_owner_identity_live', 'memory_items',
                    ['owner_id', 'identity_hash'], unique=True,
                    postgresql_where=sa.text('deleted_at IS NULL'), sqlite_where=sa.text('deleted_at IS NULL'))
    op.create_index('ix_memory_items_owner_topic', 'memory_items', ['owner_id', 'topic_id', 'updated_at'])
    op.create_index('ix_memory_items_owner_deleted', 'memory_items', ['owner_id', 'deleted_at'])
    op.create_table(
        'memory_revisions',
        sa.Column('id', sa.Uuid(), primary_key=True),
        sa.Column('item_id', sa.Uuid(), sa.ForeignKey('memory_items.id'), nullable=False),
        sa.Column('owner_id', sa.Uuid(), sa.ForeignKey('accounts.id'), nullable=False),
        sa.Column('revision_no', sa.Integer(), nullable=False),
        sa.Column('value', JSON_VALUE, nullable=False),
        sa.Column('text_repr', sa.Text(), nullable=False, server_default=''),
        sa.Column('conditions', JSON_VALUE, nullable=False),
        sa.Column('valid_from', sa.DateTime(timezone=True)),
        sa.Column('valid_to', sa.DateTime(timezone=True)),
        sa.Column('recorded_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('assertion_kind', sa.String(length=24), nullable=False, server_default='fact'),
        sa.Column('status', sa.String(length=16), nullable=False, server_default='current'),
        sa.Column('supersedes_id', sa.Uuid()),
        sa.Column('source_seq_max', sa.BigInteger(), nullable=False, server_default='0'),
        sa.Column('redacted', sa.Boolean(), nullable=False, server_default=sa.text('false')),
        sa.Column('redacted_at', sa.DateTime(timezone=True)),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint('item_id', 'revision_no', name='ux_memory_revisions_item_no'),
    )
    op.create_index('ix_memory_revisions_item_status', 'memory_revisions', ['item_id', 'status'])
    op.create_table(
        'memory_revision_supports',
        sa.Column('id', sa.Uuid(), primary_key=True),
        sa.Column('revision_id', sa.Uuid(), sa.ForeignKey('memory_revisions.id'), nullable=False),
        sa.Column('source_id', sa.Uuid(), sa.ForeignKey('memory_sources.id'), nullable=False),
        sa.Column('source_seq', sa.BigInteger(), nullable=False),
        sa.Column('span_start', sa.Integer()),
        sa.Column('span_end', sa.Integer()),
        sa.Column('span_text', sa.Text()),
        sa.Column('quote_redacted', sa.Boolean(), nullable=False, server_default=sa.text('false')),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint('revision_id', 'source_id', name='ux_memory_support_revision_source'),
    )
    op.create_index('ix_memory_support_source', 'memory_revision_supports', ['source_id'])
    op.create_table(
        'memory_conflicts',
        sa.Column('id', sa.Uuid(), primary_key=True),
        sa.Column('owner_id', sa.Uuid(), sa.ForeignKey('accounts.id'), nullable=False),
        sa.Column('item_id', sa.Uuid(), sa.ForeignKey('memory_items.id'), nullable=False),
        sa.Column('attribute_key', sa.String(length=120), nullable=False),
        sa.Column('status', sa.String(length=16), nullable=False, server_default='pending'),
        sa.Column('revision_ids', JSON_VALUE, nullable=False),
        sa.Column('detail', JSON_VALUE, nullable=False),
        sa.Column('version', sa.Integer(), nullable=False, server_default='1'),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('resolved_at', sa.DateTime(timezone=True)),
        sa.Column('resolution_revision_id', sa.Uuid()),
    )
    op.create_index('ix_memory_conflicts_owner_status', 'memory_conflicts', ['owner_id', 'status', 'created_at'])
    op.create_index('ix_memory_conflicts_item', 'memory_conflicts', ['item_id'])
    op.create_table(
        'memory_jobs',
        sa.Column('id', sa.Uuid(), primary_key=True),
        sa.Column('owner_id', sa.Uuid(), sa.ForeignKey('accounts.id'), nullable=False),
        sa.Column('kind', sa.String(length=24), nullable=False, server_default='capture'),
        sa.Column('source_id', sa.Uuid(), sa.ForeignKey('memory_sources.id')),
        sa.Column('deletion_id', sa.Uuid()),
        sa.Column('topic_hint_id', sa.Uuid(), sa.ForeignKey('memory_topics.id')),
        sa.Column('status', sa.String(length=16), nullable=False, server_default='queued'),
        sa.Column('attempts', sa.Integer(), nullable=False, server_default='0'),
        sa.Column('available_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('lease_owner', sa.String(length=64)),
        sa.Column('lease_epoch', sa.Integer(), nullable=False, server_default='0'),
        sa.Column('lease_until', sa.DateTime(timezone=True)),
        sa.Column('consent_generation', sa.Integer()),
        sa.Column('explicit', sa.Boolean(), nullable=False, server_default=sa.text('false')),
        sa.Column('idempotency_key', sa.String(length=120), nullable=False, unique=True),
        sa.Column('error_code', sa.String(length=64)),
        *_timestamps(),
    )
    op.create_index('ix_memory_jobs_status_available', 'memory_jobs', ['status', 'available_at'])
    op.create_index('ix_memory_jobs_owner_kind', 'memory_jobs', ['owner_id', 'kind', 'created_at'])
    op.create_table(
        'memory_outbox',
        sa.Column('id', sa.Uuid(), primary_key=True),
        sa.Column('job_id', sa.Uuid(), sa.ForeignKey('memory_jobs.id'), nullable=False),
        sa.Column('dispatch_no', sa.Integer(), nullable=False, server_default='1'),
        sa.Column('attempts', sa.Integer(), nullable=False, server_default='0'),
        sa.Column('available_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('published_at', sa.DateTime(timezone=True)),
        sa.Column('cancelled_at', sa.DateTime(timezone=True)),
        sa.Column('last_error_code', sa.String(length=64)),
        sa.UniqueConstraint('job_id', 'dispatch_no', name='ux_memory_outbox_job_dispatch'),
    )
    op.create_index('ix_memory_outbox_pending', 'memory_outbox', ['available_at'],
                    postgresql_where=sa.text('published_at IS NULL'))
    op.create_table(
        'memory_receipts',
        sa.Column('id', sa.Uuid(), primary_key=True),
        sa.Column('owner_id', sa.Uuid(), sa.ForeignKey('accounts.id'), nullable=False),
        sa.Column('message_id', sa.Uuid(), sa.ForeignKey('messages.id'), nullable=False),
        sa.Column('job_id', sa.Uuid(), sa.ForeignKey('memory_jobs.id')),
        sa.Column('status', sa.String(length=24), nullable=False, server_default='saving'),
        sa.Column('error_code', sa.String(length=64)),
        sa.Column('message', sa.String(length=300), nullable=False, server_default=''),
        sa.Column('expires_at', sa.DateTime(timezone=True)),
        *_timestamps(),
        sa.UniqueConstraint('message_id', name='ux_memory_receipts_message'),
    )
    op.create_index('ix_memory_receipts_owner', 'memory_receipts', ['owner_id', 'created_at'])
    op.create_table(
        'memory_deletions',
        sa.Column('id', sa.Uuid(), primary_key=True),
        sa.Column('owner_id', sa.Uuid(), sa.ForeignKey('accounts.id'), nullable=False),
        sa.Column('target_kind', sa.String(length=16), nullable=False),
        sa.Column('target_id', sa.Uuid(), nullable=False),
        sa.Column('status', sa.String(length=24), nullable=False, server_default='pending'),
        sa.Column('deadline_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('completed_at', sa.DateTime(timezone=True)),
        sa.Column('error_code', sa.String(length=64)),
        sa.Column('tombstone_id', sa.Uuid()),
    )
    op.create_index('ix_memory_deletions_owner', 'memory_deletions', ['owner_id', 'created_at'])
    op.create_table(
        'memory_cleanup_components',
        sa.Column('id', sa.Uuid(), primary_key=True),
        sa.Column('deletion_id', sa.Uuid(), sa.ForeignKey('memory_deletions.id'), nullable=False),
        sa.Column('component', sa.String(length=40), nullable=False),
        sa.Column('status', sa.String(length=24), nullable=False, server_default='pending'),
        sa.Column('attempts', sa.Integer(), nullable=False, server_default='0'),
        sa.Column('error_code', sa.String(length=64)),
        sa.Column('deadline_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('completed_at', sa.DateTime(timezone=True)),
        sa.UniqueConstraint('deletion_id', 'component', name='ux_memory_cleanup_component'),
    )
    op.create_index('ix_memory_cleanup_status', 'memory_cleanup_components', ['status', 'updated_at'])
    op.create_table(
        'memory_tombstones',
        sa.Column('id', sa.Uuid(), primary_key=True),
        sa.Column('owner_id', sa.Uuid(), sa.ForeignKey('accounts.id'), nullable=False),
        sa.Column('item_id', sa.Uuid(), nullable=False),
        sa.Column('topic_id', sa.Uuid()),
        sa.Column('attribute_key', sa.String(length=120), nullable=False),
        sa.Column('identity_hash', sa.String(length=64), nullable=False),
        sa.Column('source_seq_max', sa.BigInteger(), nullable=False, server_default='0'),
        sa.Column('deletion_id', sa.Uuid(), sa.ForeignKey('memory_deletions.id'), nullable=False),
        sa.Column('metadata_json', JSON_VALUE, nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index('ix_memory_tombstones_owner_identity', 'memory_tombstones', ['owner_id', 'identity_hash'])
    op.create_table(
        'memory_use_manifests',
        sa.Column('id', sa.Uuid(), primary_key=True),
        sa.Column('owner_id', sa.Uuid(), sa.ForeignKey('accounts.id'), nullable=False),
        sa.Column('run_id', sa.Uuid(), sa.ForeignKey('messages.id'), nullable=False),
        sa.Column('call_id', sa.Uuid(), nullable=False, unique=True),
        sa.Column('topic_id', sa.Uuid()),
        sa.Column('topic_name', sa.String(length=80)),
        sa.Column('status', sa.String(length=24), nullable=False, server_default='compiled'),
        sa.Column('visibility', sa.String(length=24), nullable=False, server_default='current'),
        sa.Column('packet_epoch', sa.Integer(), nullable=False, server_default='0'),
        sa.Column('admission_epoch', sa.Integer()),
        sa.Column('admitted_at', sa.DateTime(timezone=True)),
        sa.Column('completed_at', sa.DateTime(timezone=True)),
        sa.Column('input_digest', sa.String(length=64), nullable=False, server_default=''),
        sa.Column('prompt_fingerprint', sa.String(length=64), nullable=False, server_default=''),
        sa.Column('revision_refs', JSON_VALUE, nullable=False),
        sa.Column('candidate_refs', JSON_VALUE, nullable=False),
        sa.Column('supplement_actions', JSON_VALUE, nullable=False),
        sa.Column('budget', JSON_VALUE, nullable=False),
        sa.Column('notice', sa.String(length=300)),
        *_timestamps(),
    )
    op.create_index('ix_memory_manifests_run', 'memory_use_manifests', ['run_id', 'created_at'])
    op.create_index('ix_memory_manifests_owner', 'memory_use_manifests', ['owner_id', 'created_at'])
    op.create_table(
        'memory_projections',
        sa.Column('id', sa.Uuid(), primary_key=True),
        sa.Column('owner_id', sa.Uuid(), sa.ForeignKey('accounts.id'), nullable=False),
        sa.Column('topic_id', sa.Uuid(), sa.ForeignKey('memory_topics.id'), nullable=False),
        sa.Column('kind', sa.String(length=24), nullable=False, server_default='topic_summary'),
        sa.Column('status', sa.String(length=16), nullable=False, server_default='active'),
        sa.Column('revision_ids', JSON_VALUE, nullable=False),
        sa.Column('input_hash', sa.String(length=64), nullable=False, server_default=''),
        sa.Column('content', sa.Text(), nullable=False, server_default=''),
        sa.Column('policy_fingerprint', sa.String(length=64), nullable=False, server_default=''),
        *_timestamps(),
        sa.Column('invalidated_at', sa.DateTime(timezone=True)),
    )
    op.create_index('ux_memory_projection_active', 'memory_projections', ['owner_id', 'topic_id', 'kind'],
                    unique=True, postgresql_where=sa.text("status = 'active'"),
                    sqlite_where=sa.text("status = 'active'"))


def downgrade():
    bind = op.get_bind()
    for name in ('memory_use_manifests', 'memory_revisions', 'memory_items', 'memory_sources',
                 'memory_topics', 'memory_receipts', 'memory_jobs'):
        if bind.scalar(sa.text(f'SELECT count(*) FROM {name}')):
            raise RuntimeError('Personal memory records exist; retain the tables when rolling back application code.')
    op.drop_table('memory_projections')
    op.drop_index('ix_memory_manifests_owner', table_name='memory_use_manifests')
    op.drop_index('ix_memory_manifests_run', table_name='memory_use_manifests')
    op.drop_table('memory_use_manifests')
    op.drop_index('ix_memory_tombstones_owner_identity', table_name='memory_tombstones')
    op.drop_table('memory_tombstones')
    op.drop_index('ix_memory_cleanup_status', table_name='memory_cleanup_components')
    op.drop_table('memory_cleanup_components')
    op.drop_index('ix_memory_deletions_owner', table_name='memory_deletions')
    op.drop_table('memory_deletions')
    op.drop_index('ix_memory_receipts_owner', table_name='memory_receipts')
    op.drop_table('memory_receipts')
    op.drop_index('ix_memory_outbox_pending', table_name='memory_outbox')
    op.drop_table('memory_outbox')
    op.drop_index('ix_memory_jobs_owner_kind', table_name='memory_jobs')
    op.drop_index('ix_memory_jobs_status_available', table_name='memory_jobs')
    op.drop_table('memory_jobs')
    op.drop_index('ix_memory_conflicts_item', table_name='memory_conflicts')
    op.drop_index('ix_memory_conflicts_owner_status', table_name='memory_conflicts')
    op.drop_table('memory_conflicts')
    op.drop_index('ix_memory_support_source', table_name='memory_revision_supports')
    op.drop_table('memory_revision_supports')
    op.drop_index('ix_memory_revisions_item_status', table_name='memory_revisions')
    op.drop_table('memory_revisions')
    op.drop_index('ix_memory_items_owner_deleted', table_name='memory_items')
    op.drop_index('ix_memory_items_owner_topic', table_name='memory_items')
    op.drop_index('ux_memory_items_owner_identity_live', table_name='memory_items')
    op.drop_table('memory_items')
    op.drop_table('memory_attribute_definitions')
    op.drop_index('ix_memory_sources_owner_status_seq', table_name='memory_sources')
    op.drop_table('memory_sources')
    op.drop_index('ix_memory_topics_owner_status', table_name='memory_topics')
    op.drop_table('memory_topics')
    op.drop_table('memory_subjects')
    op.drop_index('ix_sessions_memory_topic', table_name='sessions')
    op.drop_column('sessions', 'memory_topic_id')
