"""Persistent sessions, assistant-owned runs and committed event stream."""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

revision = '0009_qa_messages'
down_revision = '0008_chunk_indexes'
branch_labels = depends_on = None


def upgrade():
    op.create_table('sessions',
        sa.Column('id', sa.Uuid(), primary_key=True),
        sa.Column('workspace_id', sa.Uuid(), nullable=False),
        *[sa.Column(key, sa.Uuid()) for key in ('principal_id', 'memory_subject_id', 'agent_id')],
        sa.Column('external_session_ref', sa.String(255)),
        sa.Column('title', sa.String(100), nullable=False),
        sa.Column('description', sa.Text(), nullable=False),
        sa.Column('channel', sa.String(32), nullable=False),
        sa.Column('last_request_state', JSONB(), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('deleted_at', sa.DateTime(timezone=True)))
    op.create_index('ix_sessions_workspace_updated', 'sessions', ['workspace_id', 'updated_at', 'id'])
    op.create_table('messages',
        sa.Column('id', sa.Uuid(), primary_key=True),
        sa.Column('session_id', sa.Uuid(), sa.ForeignKey('sessions.id'), nullable=False),
        sa.Column('request_id', sa.Uuid(), nullable=False),
        sa.Column('role', sa.String(16), nullable=False),
        sa.Column('user_message_id', sa.Uuid(), sa.ForeignKey('messages.id')),
        sa.Column('retry_of_message_id', sa.Uuid(), sa.ForeignKey('messages.id')),
        sa.Column('attempt_no', sa.Integer(), nullable=False),
        sa.Column('content', sa.Text(), nullable=False),
        sa.Column('run_state', sa.String(24)),
        sa.Column('stage', sa.String(40)),
        *[sa.Column(key, JSONB(), nullable=False) for key in
          ('execution_context', 'knowledge_references', 'usage', 'error', 'diagnostics')],
        sa.Column('last_seq', sa.Integer(), nullable=False),
        sa.Column('owner', sa.String(36)),
        sa.Column('lease_epoch', sa.Integer(), nullable=False),
        sa.Column('lease_until', sa.DateTime(timezone=True)),
        sa.Column('cancel_requested_at', sa.DateTime(timezone=True)),
        sa.Column('channel', sa.String(32), nullable=False),
        sa.Column('agent_id', sa.Uuid()),
        sa.Column('model_id', sa.String(255)),
        *[sa.Column(key, JSONB(), nullable=False) for key in
          ('agent_steps', 'used_memories', 'mentioned_items', 'images', 'attachments')],
        sa.Column('is_fallback', sa.Boolean()),
        sa.Column('agent_duration_ms', sa.BigInteger()),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False))
    op.create_index('ix_messages_session_order', 'messages', ['session_id', 'created_at', 'id'])
    op.create_index('ix_messages_claim', 'messages', ['run_state', 'created_at'])
    op.create_index('ux_messages_session_active', 'messages', ['session_id'], unique=True,
        postgresql_where=sa.text("role = 'assistant' AND run_state IN ('queued','running','stopping')"))
    op.create_table('qa_requests',
        sa.Column('workspace_id', sa.Uuid(), nullable=False),
        sa.Column('session_id', sa.Uuid(), sa.ForeignKey('sessions.id'), primary_key=True),
        sa.Column('request_id', sa.Uuid(), primary_key=True),
        sa.Column('payload_hash', sa.String(64), nullable=False),
        sa.Column('user_message_id', sa.Uuid(), sa.ForeignKey('messages.id'), nullable=False),
        sa.Column('assistant_message_id', sa.Uuid(), sa.ForeignKey('messages.id'), nullable=False))
    op.create_table('run_events',
        sa.Column('run_id', sa.Uuid(), sa.ForeignKey('messages.id'), primary_key=True),
        sa.Column('seq', sa.Integer(), primary_key=True),
        sa.Column('event_type', sa.String(32), nullable=False),
        sa.Column('protocol_version', sa.Integer(), nullable=False),
        sa.Column('data', JSONB(), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False))


def downgrade():
    for name in ('run_events', 'qa_requests', 'messages', 'sessions'):
        op.drop_table(name)
