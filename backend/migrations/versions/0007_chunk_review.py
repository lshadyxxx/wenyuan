"""Immutable review evidence and explicit revision confirmations."""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

revision = '0007_chunk_review'
down_revision = '0006_resource_lifecycle'
branch_labels = depends_on = None

def upgrade():
    op.add_column('chunks', sa.Column('toggle_version', sa.Integer(), nullable=False, server_default='1'))
    op.add_column('chunks', sa.Column('confirmation_version', sa.Integer(), nullable=False, server_default='0'))
    op.create_table('chunk_checks',
        sa.Column('id', sa.Uuid(), primary_key=True),
        sa.Column('revision_id', sa.Uuid(), sa.ForeignKey('chunk_revisions.id'), nullable=False),
        sa.Column('body_hash', sa.String(64), nullable=False),
        sa.Column('rules_version', sa.String(64), nullable=False),
        sa.Column('config_fingerprint', sa.String(64), nullable=False),
        sa.Column('evidence_fingerprint', sa.String(64), nullable=False),
        sa.Column('report', JSONB(), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False))
    op.create_index('ix_chunk_checks_revision_id', 'chunk_checks', ['revision_id'])
    op.create_table('chunk_confirmations',
        sa.Column('id', sa.Uuid(), primary_key=True),
        sa.Column('chunk_id', sa.Uuid(), sa.ForeignKey('chunks.id'), nullable=False),
        sa.Column('revision_id', sa.Uuid(), sa.ForeignKey('chunk_revisions.id'), nullable=False),
        sa.Column('check_id', sa.Uuid(), sa.ForeignKey('chunk_checks.id'), nullable=False, unique=True),
        sa.Column('version', sa.Integer(), nullable=False),
        sa.Column('accepted_warning_codes', JSONB(), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint('chunk_id', 'version', name='ux_chunk_confirmation_version'))

def downgrade():
    op.drop_table('chunk_confirmations')
    op.drop_table('chunk_checks')
    op.drop_column('chunks', 'confirmation_version')
    op.drop_column('chunks', 'toggle_version')
