"""Persist administrator enablement independently of discovery."""
from alembic import op
import sqlalchemy as sa

revision = '0026_capability_enabled'
down_revision = '0025_task_dock_terminal'
branch_labels = depends_on = None


def upgrade():
    op.add_column('capability_entries', sa.Column('enabled', sa.Boolean(),
        nullable=False, server_default=sa.true()))


def downgrade():
    op.drop_column('capability_entries', 'enabled')
