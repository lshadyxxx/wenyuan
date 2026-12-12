"""Token usage quota (single row) and the alerts raised against it."""
from alembic import op
import sqlalchemy as sa

revision = '0029_usage_quota'
down_revision = '0028_memory_job_trace'
branch_labels = depends_on = None


def upgrade():
    op.create_table('usage_quota',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('workspace_day', sa.BigInteger()),
        sa.Column('workspace_month', sa.BigInteger()),
        sa.Column('account_day', sa.BigInteger()),
        sa.Column('account_month', sa.BigInteger()),
        sa.Column('warn_ratio', sa.Integer(), nullable=False, server_default='80'),
        sa.Column('updated_by', sa.Uuid()),
        sa.Column('updated_at', sa.DateTime(timezone=True)),
    )
    op.create_table('usage_alerts',
        sa.Column('id', sa.Uuid(), primary_key=True),
        sa.Column('source_type', sa.String(32), nullable=False),
        sa.Column('scope', sa.String(16), nullable=False),
        sa.Column('account_key', sa.String(36), nullable=False),
        sa.Column('period', sa.String(8), nullable=False),
        sa.Column('period_start', sa.Date(), nullable=False),
        sa.Column('level', sa.String(8), nullable=False),
        sa.Column('limit_tokens', sa.BigInteger(), nullable=False),
        sa.Column('warn_ratio', sa.Integer(), nullable=False),
        sa.Column('used_tokens', sa.BigInteger(), nullable=False),
        sa.Column('triggered_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('acknowledged_by', sa.Uuid()),
        sa.Column('acknowledged_at', sa.DateTime(timezone=True)),
        sa.UniqueConstraint('source_type', 'scope', 'account_key', 'period', 'period_start', 'level',
            'limit_tokens', 'warn_ratio', name='uq_usage_alerts_current'),
    )
    op.create_index('ix_usage_alerts_period', 'usage_alerts', ['period', 'period_start'])


def downgrade():
    op.drop_index('ix_usage_alerts_period', table_name='usage_alerts')
    op.drop_table('usage_alerts')
    op.drop_table('usage_quota')
