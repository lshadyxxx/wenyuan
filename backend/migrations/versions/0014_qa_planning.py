"""Versioned QA planning and visible task results; old messages remain empty."""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

revision = '0014_qa_planning'
down_revision = '0013_accounts'
branch_labels = depends_on = None


def upgrade():
    for name in ('planning_context', 'result_context'):
        op.add_column('messages', sa.Column(name, JSONB().with_variant(sa.JSON(), 'sqlite'),
            nullable=False, server_default=sa.text("'{}'")))


def downgrade():
    # Removing populated records would destroy the audit trail.
    if op.get_bind().scalar(sa.text(
        "SELECT count(*) FROM messages WHERE CAST(planning_context AS TEXT) <> '{}' OR CAST(result_context AS TEXT) <> '{}'")):
        raise RuntimeError('QA planning records exist; retain columns when rolling back application code.')
    op.drop_column('messages', 'result_context')
    op.drop_column('messages', 'planning_context')
