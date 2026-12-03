"""Durable revision indexing and independent active index identity."""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB
revision = '0008_chunk_indexes'
down_revision = '0007_chunk_review'
branch_labels = depends_on = None

def upgrade():
    op.add_column('chunks', sa.Column('active_index_id', sa.Uuid(), nullable=True))
    op.create_table('chunk_indexes',
        sa.Column('id',sa.Uuid(),primary_key=True),
        sa.Column('chunk_id',sa.Uuid(),sa.ForeignKey('chunks.id'),nullable=False),
        sa.Column('revision_id',sa.Uuid(),sa.ForeignKey('chunk_revisions.id'),nullable=False),
        sa.Column('confirmation_id',sa.Uuid(),sa.ForeignKey('chunk_confirmations.id'),nullable=False,unique=True),
        sa.Column('step_id',sa.Uuid(),sa.ForeignKey('task_steps.id'),nullable=False,unique=True),
        sa.Column('config_fingerprint',sa.String(64),nullable=False),
        sa.Column('input_hash',sa.String(64),nullable=False),
        sa.Column('token_count',sa.Integer(),nullable=True),
        sa.Column('status',sa.String(24),nullable=False),
        sa.Column('phase',sa.String(24),nullable=False),
        sa.Column('vector',JSONB(),nullable=True),
        sa.Column('retry_count',sa.Integer(),nullable=False),
        sa.Column('error_code',sa.String(64),nullable=True),
        sa.Column('verified_at',sa.DateTime(timezone=True),nullable=True),
        sa.Column('created_at',sa.DateTime(timezone=True),nullable=False),
        sa.Column('updated_at',sa.DateTime(timezone=True),nullable=False))
    op.create_index('ix_chunk_indexes_chunk_id','chunk_indexes',['chunk_id'])
    op.create_index('ix_chunk_indexes_state','chunk_indexes',['status','created_at'])

def downgrade():
    op.drop_table('chunk_indexes')
    op.drop_column('chunks','active_index_id')
