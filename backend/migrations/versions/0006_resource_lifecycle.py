"""Keep originals and histories while revoking resource visibility and delivery."""
from alembic import op
import sqlalchemy as sa

revision = '0006_resource_lifecycle'
down_revision = '0005_task_stages'
branch_labels = depends_on = None


def upgrade():
    op.add_column('knowledge_bases', sa.Column('edit_version', sa.Integer(), nullable=False, server_default='1'))
    op.add_column('documents', sa.Column('deleted_at', sa.DateTime(timezone=True)))
    op.add_column('task_outbox', sa.Column('cancelled_at', sa.DateTime(timezone=True)))


def downgrade():
    op.drop_column('task_outbox', 'cancelled_at')
    op.drop_column('documents', 'deleted_at')
    op.drop_column('knowledge_bases', 'edit_version')
