"""Parser attempts, preserved artifacts and unconfirmed chunk drafts."""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

revision = '0003_parsing_drafts'
down_revision = '0002_documents_and_tasks'
branch_labels = None
depends_on = None


def col(name, type_, nullable=False, **kwargs):
    return sa.Column(name, type_, nullable=nullable, **kwargs)


def uid(name, target=None, nullable=False, **kwargs):
    return sa.Column(name, sa.Uuid(), *([sa.ForeignKey(target)] if target else []), nullable=nullable, **kwargs)


def upgrade():
    op.create_table('parsing_attempts', uid('id', primary_key=True), uid('task_id', 'tasks.id', unique=True),
        uid('document_id', 'documents.id'), col('parser', sa.String(32)), col('phase', sa.String(32)),
        col('config_snapshot', JSONB()), col('config_fingerprint', sa.String(64)),
        col('remote_batch_id', sa.String(128), True), col('upload_url', sa.Text(), True), col('result_url', sa.Text(), True),
        col('remote_state', sa.String(32), True), col('retry_count', sa.Integer()),
        col('wait_started_at', sa.DateTime(timezone=True), True), col('wait_deadline', sa.DateTime(timezone=True), True),
        col('wait_windows', JSONB()), col('warnings', JSONB()), col('page_states', JSONB()),
        col('created_at', sa.DateTime(timezone=True)), col('updated_at', sa.DateTime(timezone=True)))
    op.create_table('parsing_artifacts', uid('id', primary_key=True), uid('attempt_id', 'parsing_attempts.id'),
        col('name', sa.String(512)), col('kind', sa.String(32)), col('media_type', sa.String(100)),
        col('bucket', sa.String(63)), col('object_key', sa.String(512), unique=True), col('size_bytes', sa.BigInteger()),
        col('sha256', sa.String(64)), sa.UniqueConstraint('attempt_id','name',name='ux_parsing_artifact_name'))
    op.create_table('draft_sets', uid('id', primary_key=True), uid('attempt_id','parsing_attempts.id',unique=True),
        uid('document_id','documents.id'), uid('source_file_id','source_files.id'), col('core_version',sa.String(64)),
        col('diagnostics',JSONB()), col('warnings',JSONB()), col('created_at',sa.DateTime(timezone=True)))
    op.create_table('chunks', uid('id',primary_key=True), uid('draft_set_id','draft_sets.id'), uid('document_id','documents.id'),
        uid('parent_id','chunks.id',nullable=True), col('kind',sa.String(16)), col('seq',sa.Integer()),
        col('enabled',sa.Boolean()), col('edit_version',sa.Integer()), uid('draft_revision_id',nullable=True),
        uid('confirmed_revision_id',nullable=True), uid('active_revision_id',nullable=True),
        sa.UniqueConstraint('draft_set_id','kind','seq',name='ux_chunks_draft_order'))
    op.create_table('chunk_revisions',uid('id',primary_key=True),uid('chunk_id','chunks.id'), col('revision',sa.Integer()),
        col('content',sa.Text()), col('context_header',sa.Text()), col('source_start',sa.Integer()), col('source_end',sa.Integer()),
        col('source_locations',JSONB()), col('warnings',JSONB()), col('created_at',sa.DateTime(timezone=True)),
        sa.UniqueConstraint('chunk_id','revision',name='ux_chunk_revision'))


def downgrade():
    for name in ['chunk_revisions','chunks','draft_sets','parsing_artifacts','parsing_attempts']:
        op.drop_table(name)
