"""Link a memory capture job to the run that queued it, for tracing only."""
from alembic import op
import sqlalchemy as sa

revision = '0028_memory_job_trace'
down_revision = '0027_trace_spans'
branch_labels = depends_on = None


def upgrade():
    op.add_column('memory_jobs', sa.Column('trace_id', sa.Uuid(), nullable=True))


def downgrade():
    with op.batch_alter_table('memory_jobs') as batch:
        batch.drop_column('trace_id')
