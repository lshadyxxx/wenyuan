"""Auditable long-session summaries; original messages are never replaced.

One ``active`` record per session; superseded/invalidated rows stay for audit.
``covered_rounds`` records the exact messages a summary was generated from so a
later request can invalidate it after a deletion or edit.
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

revision = '0017_conversation_summaries'
down_revision = '0016_capability_registry'
branch_labels = depends_on = None


def upgrade():
    op.create_table(
        'conversation_summaries',
        sa.Column('id', sa.Uuid(), primary_key=True),
        sa.Column('session_id', sa.Uuid(), sa.ForeignKey('sessions.id'), nullable=False),
        sa.Column('status', sa.String(length=16), nullable=False, server_default='active'),
        sa.Column('generation', sa.Integer(), nullable=False, server_default='1'),
        sa.Column('origin_user_id', sa.Uuid(), nullable=False),
        sa.Column('origin_answer_id', sa.Uuid(), nullable=False),
        sa.Column('covered_rounds', JSONB().with_variant(sa.JSON(), 'sqlite'), nullable=False),
        sa.Column('covered_hash', sa.String(length=64), nullable=False),
        sa.Column('covered_count', sa.Integer(), nullable=False),
        sa.Column('summary', sa.Text(), nullable=False),
        sa.Column('prompt_version', sa.String(length=32), nullable=False),
        sa.Column('model_name', sa.String(length=255), nullable=False),
        sa.Column('estimated_input_bytes', sa.Integer(), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('superseded_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('invalidated_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('invalidation_reason', sa.String(length=64), nullable=True),
    )
    op.create_index('ix_conversation_summaries_session_status', 'conversation_summaries',
        ['session_id', 'status'])
    op.create_index('ux_conversation_summaries_active', 'conversation_summaries', ['session_id'],
        unique=True, postgresql_where=sa.text("status = 'active'"),
        sqlite_where=sa.text("status = 'active'"))


def downgrade():
    # Summaries are derived, but silently discarding an audit trail is not a
    # safe rollback while records exist.
    if op.get_bind().scalar(sa.text('SELECT count(*) FROM conversation_summaries')):
        raise RuntimeError('Conversation summaries exist; retain the table when rolling back application code.')
    op.drop_index('ux_conversation_summaries_active', table_name='conversation_summaries')
    op.drop_index('ix_conversation_summaries_session_status', table_name='conversation_summaries')
    op.drop_table('conversation_summaries')
