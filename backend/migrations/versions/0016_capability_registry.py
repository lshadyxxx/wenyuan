"""Capability registry: registered MCP/Skill capabilities and their call audit.

Administrative record only.  Whether a capability may actually run stays the QA
planner's concern via its ``capabilities`` contract (capability_gap when a task
needs an unregistered/unavailable capability).  Call payloads are referenced, not
stored as loose plaintext.
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = '0016_capability_registry'
down_revision = '0015_agent_checkpoint_fences'
branch_labels = depends_on = None


def upgrade():
    op.create_table(
        'capability_entries',
        sa.Column('id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('source', sa.String(length=16), nullable=False),
        sa.Column('name', sa.String(length=128), nullable=False),
        sa.Column('origin_path', sa.String(length=512), nullable=True),
        sa.Column('origin_version', sa.String(length=64), nullable=True),
        sa.Column('schema_fingerprint', sa.String(length=64), nullable=True),
        sa.Column('description', sa.String(length=512), nullable=False, server_default=''),
        sa.Column('status', sa.String(length=24), nullable=False, server_default='registered'),
        sa.Column('mock_payload', sa.String(length=32), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('source', 'name', name='uq_capability_source_name'),
    )
    op.create_table(
        'capability_calls',
        sa.Column('id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('entry_id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('run_id', postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column('message_id', postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column('args_fingerprint', sa.String(length=64), nullable=False),
        sa.Column('status', sa.String(length=24), nullable=False),
        sa.Column('result_kind', sa.String(length=32), nullable=True),
        sa.Column('result_ref', sa.String(length=512), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index('ix_capability_calls_entry_id', 'capability_calls', ['entry_id'])


def downgrade():
    op.drop_index('ix_capability_calls_entry_id', table_name='capability_calls')
    op.drop_table('capability_calls')
    op.drop_table('capability_entries')