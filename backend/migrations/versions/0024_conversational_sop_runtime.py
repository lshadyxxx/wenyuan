"""Durable task commands and per-operation attempts; preserve existing expiry."""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

revision = '0024_conversational_sop_runtime'
down_revision = '0023_memory_full_scope_contract'
branch_labels = depends_on = None


def upgrade():
    value = sa.JSON().with_variant(JSONB(), 'postgresql')
    op.add_column('skill_tasks', sa.Column('origin_session_id', sa.Uuid(), nullable=True))
    op.add_column('skill_tasks', sa.Column('runtime', value, nullable=False, server_default='{}'))
    op.execute(sa.text('UPDATE skill_tasks SET origin_session_id = session_id'))
    op.execute(sa.text('UPDATE skill_tasks SET runtime = \'{"legacy_budget_unknown": true}\''))
    op.create_table('skill_commands',
        sa.Column('id', sa.Uuid(), primary_key=True),
        sa.Column('principal_id', sa.Uuid(), nullable=False),
        sa.Column('task_id', sa.Uuid(), sa.ForeignKey('skill_tasks.id'), nullable=False),
        sa.Column('source_session_id', sa.Uuid(), nullable=False),
        sa.Column('action', sa.String(32), nullable=False),
        sa.Column('payload_hash', sa.String(64), nullable=False),
        sa.Column('status', sa.String(16), nullable=False),
        sa.Column('result', value, nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False))
    op.create_table('skill_operations',
        sa.Column('id', sa.Uuid(), primary_key=True),
        sa.Column('task_id', sa.Uuid(), sa.ForeignKey('skill_tasks.id'), nullable=False),
        sa.Column('operation_key', sa.String(64), nullable=False),
        sa.Column('tool_name', sa.String(128), nullable=False),
        sa.Column('attempts', sa.Integer(), nullable=False),
        sa.Column('receipts', value, nullable=False),
        sa.UniqueConstraint('task_id','operation_key',name='uq_skill_operation'))


def downgrade():
    db = op.get_bind()
    if db.scalar(sa.text('SELECT count(*) FROM skill_commands')) or db.scalar(sa.text('SELECT count(*) FROM skill_operations')):
        raise RuntimeError('Task command/operation history must be retained; drain and export before downgrade.')
    op.drop_table('skill_operations')
    op.drop_table('skill_commands')
    op.drop_column('skill_tasks', 'runtime')
    op.drop_column('skill_tasks', 'origin_session_id')
