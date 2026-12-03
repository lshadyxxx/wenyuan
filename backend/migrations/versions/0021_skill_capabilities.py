"""Account-granted Skill entries, knowledge bindings and real tool audit."""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

revision = '0021_skill_capabilities'
down_revision = '0020_memory_claim_spans'
branch_labels = depends_on = None

def entry_columns():
    return [
    sa.Column('server_id', sa.String(64)),
    sa.Column('access', sa.String(8), nullable=False, server_default='read'),
    sa.Column('content_sha256', sa.String(64)),
    sa.Column('manifest', JSONB().with_variant(sa.JSON(), 'sqlite'), nullable=False, server_default='{}'),
    sa.Column('status_reason', sa.String(256)),
    sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
]
def call_columns():
    return [
    sa.Column('account_id', sa.Uuid()),
    sa.Column('skill_entry_id', sa.Uuid()),
    sa.Column('started_at', sa.DateTime(timezone=True)),
    sa.Column('finished_at', sa.DateTime(timezone=True)),
    sa.Column('error_code', sa.String(64)),
    sa.Column('result_sha256', sa.String(64)),
]


def upgrade():
    with op.batch_alter_table('capability_entries') as batch:
        for column in entry_columns():
            batch.add_column(column)
    with op.batch_alter_table('capability_calls') as batch:
        for column in call_columns():
            batch.add_column(column)
    op.create_table('capability_grants',
        sa.Column('account_id', sa.Uuid(), sa.ForeignKey('accounts.id'), primary_key=True),
        sa.Column('entry_id', sa.Uuid(), sa.ForeignKey('capability_entries.id'), primary_key=True),
        sa.Column('granted_by', sa.Uuid(), sa.ForeignKey('accounts.id'), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False))
    op.create_table('skill_kb_bindings',
        sa.Column('entry_id', sa.Uuid(), sa.ForeignKey('capability_entries.id'), primary_key=True),
        sa.Column('knowledge_base_id', sa.Uuid(), sa.ForeignKey('knowledge_bases.id'), primary_key=True),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False))


def downgrade():
    op.drop_table('skill_kb_bindings')
    op.drop_table('capability_grants')
    with op.batch_alter_table('capability_calls') as batch:
        for column in reversed(call_columns()):
            batch.drop_column(column.name)
    with op.batch_alter_table('capability_entries') as batch:
        for column in reversed(entry_columns()):
            batch.drop_column(column.name)
