"""Persist fenced execution evidence without inventing historical durations."""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

revision = '0005_task_stages'
down_revision = '0004_processing_generations'
branch_labels = depends_on = None


def upgrade():
    op.create_table('task_stages',
        sa.Column('id', sa.Uuid(), primary_key=True),
        sa.Column('task_id', sa.Uuid(), sa.ForeignKey('tasks.id'), nullable=False),
        sa.Column('step_id', sa.Uuid(), sa.ForeignKey('task_steps.id'), nullable=False),
        sa.Column('lease_epoch', sa.Integer(), nullable=False),
        sa.Column('parent_id', sa.Uuid(), sa.ForeignKey('task_stages.id')),
        sa.Column('retry_of_id', sa.Uuid(), sa.ForeignKey('task_stages.id')),
        sa.Column('attempt_id', sa.Uuid(), sa.ForeignKey('parsing_attempts.id')),
        sa.Column('generation_id', sa.Uuid(), sa.ForeignKey('processing_generations.id')),
        sa.Column('name', sa.String(64), nullable=False),
        sa.Column('position', sa.Integer(), nullable=False),
        sa.Column('status', sa.String(24), nullable=False),
        sa.Column('reason_code', sa.String(64)),
        sa.Column('error_code', sa.String(64)),
        sa.Column('counts', JSONB(), nullable=False),
        sa.Column('started_at', sa.DateTime(timezone=True)),
        sa.Column('finished_at', sa.DateTime(timezone=True)),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint('step_id', 'lease_epoch', 'name', name='ux_task_stage_execution_name'))
    op.create_index('ix_task_stages_task_created', 'task_stages', ['task_id', 'created_at'])
    # Old tasks retain their original facts. Missing instrumentation is reported
    # by the read API, never backfilled as fabricated completed stages.


def downgrade():
    op.drop_index('ix_task_stages_task_created', table_name='task_stages')
    op.drop_table('task_stages')
