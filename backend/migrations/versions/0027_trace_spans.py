"""Call-level trace spans for chat model calls and tool calls."""
from alembic import op
import sqlalchemy as sa

revision = '0027_trace_spans'
down_revision = '0026_capability_enabled'
branch_labels = depends_on = None


def upgrade():
    op.create_table('trace_spans',
        sa.Column('id', sa.Uuid(), primary_key=True),
        sa.Column('trace_id', sa.Uuid()),
        sa.Column('task_id', sa.Uuid()),
        sa.Column('account_id', sa.Uuid()),
        sa.Column('kind', sa.String(16), nullable=False),
        sa.Column('operation', sa.String(32), nullable=False),
        sa.Column('purpose', sa.String(40), nullable=False),
        sa.Column('method', sa.String(16)),
        sa.Column('request_model', sa.String(128)),
        sa.Column('response_model', sa.String(128)),
        sa.Column('provider_config_sha256', sa.String(64)),
        sa.Column('prompt_id', sa.String(96)),
        sa.Column('tool_name', sa.String(128)),
        sa.Column('tool_schema_sha256', sa.String(64)),
        sa.Column('input_tokens', sa.Integer()),
        sa.Column('output_tokens', sa.Integer()),
        sa.Column('cost_micro', sa.BigInteger()),
        sa.Column('currency', sa.String(3)),
        sa.Column('started_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('duration_ms', sa.Integer(), nullable=False),
        sa.Column('first_token_ms', sa.Integer()),
        sa.Column('status', sa.String(16), nullable=False),
        sa.Column('error_code', sa.String(64)),
        sa.Column('finish_reason', sa.String(32)),
        sa.Column('dispatch_id', sa.String(36)),
        sa.Column('background', sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column('request_sha256', sa.String(64)),
        sa.Column('response_sha256', sa.String(64)),
        sa.Column('content_captured', sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column('content_ref', sa.String(256)),
    )
    op.create_index('ix_trace_spans_trace_started', 'trace_spans', ['trace_id', 'started_at'])
    op.create_index('ix_trace_spans_account_started', 'trace_spans', ['account_id', 'started_at'])
    op.create_index('ix_trace_spans_started', 'trace_spans', ['started_at'])
    op.create_index('ix_trace_spans_purpose_started', 'trace_spans', ['purpose', 'started_at'])


def downgrade():
    op.drop_index('ix_trace_spans_purpose_started', table_name='trace_spans')
    op.drop_index('ix_trace_spans_started', table_name='trace_spans')
    op.drop_index('ix_trace_spans_account_started', table_name='trace_spans')
    op.drop_index('ix_trace_spans_trace_started', table_name='trace_spans')
    op.drop_table('trace_spans')
