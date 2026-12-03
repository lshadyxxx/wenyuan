"""Write-fenced reference-only agent checkpoints.

Stores LangGraph control state (references, step counter, interrupt/resume
hooks) for the future agent loop.  Content stays in artifacts/turn_context;
these tables hold only JSON-safe references.  The ``_v1_fence`` column lets a
write require a live run-owning lease before it is accepted.
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = '0015_agent_checkpoint_fences'
down_revision = '0014_qa_planning'
branch_labels = depends_on = None


def upgrade():
    op.create_table(
        'ai_graph_checkpoints',
        sa.Column('thread_id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('checkpoint_ns', sa.String(length=128), nullable=False),
        sa.Column('checkpoint_id', sa.String(length=32), nullable=False),
        sa.Column('parent_checkpoint_id', sa.String(length=32), nullable=True),
        sa.Column('passed_checkpoint_config', sa.String(length=1024), nullable=True),
        sa.Column('checkpoint', postgresql.JSONB().with_variant(sa.JSON(), 'sqlite'), nullable=False),
        sa.Column('metadata', postgresql.JSONB().with_variant(sa.JSON(), 'sqlite'), nullable=False),
        sa.Column('graph_run_id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('lease_until', sa.DateTime(timezone=True), nullable=True),
        sa.Column('_v1_fence', sa.Boolean(), nullable=False, server_default=sa.text('true')),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint('thread_id', 'checkpoint_ns', 'checkpoint_id'),
    )
    op.create_table(
        'ai_graph_writes',
        sa.Column('thread_id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('checkpoint_ns', sa.String(length=128), nullable=False),
        sa.Column('checkpoint_id', sa.String(length=32), nullable=False),
        sa.Column('task_id', sa.String(length=64), nullable=False),
        sa.Column('idx', sa.BigInteger(), nullable=False),
        sa.Column('channel', sa.String(length=128), nullable=False),
        sa.Column('type', sa.String(length=64), nullable=True),
        sa.Column('serialized_value', sa.LargeBinary(), nullable=False),
        sa.PrimaryKeyConstraint('thread_id', 'checkpoint_ns', 'checkpoint_id', 'task_id', 'idx', 'channel'),
    )


def downgrade():
    op.drop_table('ai_graph_writes')
    op.drop_table('ai_graph_checkpoints')