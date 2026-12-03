"""Durable conversation Skill tasks and user interaction requests."""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

revision = '0022_skill_tasks'
down_revision = '0021_skill_capabilities'
branch_labels = depends_on = None


def upgrade():
    value = JSONB().with_variant(sa.JSON(), 'sqlite')
    op.create_table('skill_tasks',
        sa.Column('id', sa.Uuid(), primary_key=True),
        sa.Column('session_id', sa.Uuid(), sa.ForeignKey('sessions.id'), nullable=False),
        sa.Column('principal_id', sa.Uuid(), nullable=False),
        sa.Column('skill_id', sa.Uuid(), sa.ForeignKey('capability_entries.id'), nullable=False),
        sa.Column('skill_sha256', sa.String(64), nullable=False),
        sa.Column('status', sa.String(16), nullable=False),
        sa.Column('version', sa.Integer(), nullable=False),
        sa.Column('parameters', value, nullable=False),
        sa.Column('field_sources', value, nullable=False),
        sa.Column('scope', value, nullable=False),
        sa.Column('last_run_id', sa.Uuid()),
        sa.Column('result_run_id', sa.Uuid()),
        sa.Column('expires_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False))
    op.create_index('ix_skill_tasks_session', 'skill_tasks', ['session_id', 'updated_at'])
    op.create_table('skill_interactions',
        sa.Column('id', sa.Uuid(), primary_key=True),
        sa.Column('task_id', sa.Uuid(), sa.ForeignKey('skill_tasks.id'), nullable=False),
        sa.Column('run_id', sa.Uuid(), sa.ForeignKey('messages.id'), nullable=False),
        sa.Column('task_version', sa.Integer(), nullable=False),
        sa.Column('kind', sa.String(16), nullable=False),
        sa.Column('status', sa.String(16), nullable=False),
        sa.Column('payload', value, nullable=False),
        sa.Column('checkpoint', value, nullable=False),
        sa.Column('resume_at', sa.String(32), nullable=False),
        sa.Column('fingerprint', sa.String(64), nullable=False),
        sa.Column('response_request_id', sa.Uuid()),
        sa.Column('response_digest', sa.String(64)),
        sa.Column('response_run_id', sa.Uuid()),
        sa.Column('response', value),
        sa.Column('expires_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False))
    op.create_index('ix_skill_interactions_task', 'skill_interactions', ['task_id', 'status'])


def downgrade():
    op.drop_index('ix_skill_interactions_task', table_name='skill_interactions')
    op.drop_table('skill_interactions')
    op.drop_index('ix_skill_tasks_session', table_name='skill_tasks')
    op.drop_table('skill_tasks')
