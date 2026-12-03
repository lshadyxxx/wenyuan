"""Session attachment sources and frozen answer inputs; no implicit KB documents."""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql
revision='0012_chat_attachments'
down_revision='0011_parsing_attempt_sequence'
branch_labels=depends_on=None


def uid(name,target=None,nullable=False,**kwargs):
    return sa.Column(name,sa.Uuid(),*([sa.ForeignKey(target)] if target else []),nullable=nullable,**kwargs)
def stamp(name,nullable=False):
    return sa.Column(name,sa.DateTime(timezone=True),nullable=nullable)
def string(name,length,nullable=False,**kwargs):
    return sa.Column(name,sa.String(length),nullable=nullable,**kwargs)
def js(name,default='{}'):
    return sa.Column(name,postgresql.JSONB(),nullable=False,server_default=sa.text("'"+default+"'::jsonb"))


def upgrade():
    op.create_table('attachment_batches',uid('id',primary_key=True),uid('session_id','sessions.id'),uid('workspace_id'),uid('request_id'),
        string('payload_hash',64),js('results','[]'),stamp('created_at'),sa.UniqueConstraint('session_id','request_id',name='ux_attachment_batch_request'))
    op.create_table('attachments',uid('id',primary_key=True),uid('session_id','sessions.id'),uid('workspace_id'),uid('batch_id','attachment_batches.id'),uid('client_id'),
        string('filename',255),string('format',16),string('media_type',128),sa.Column('size_bytes',sa.BigInteger(),nullable=False),string('source_hash',64),
        string('bucket',63),string('object_key',512,unique=True),string('parser',32),js('config_snapshot'),string('parse_status',32),
        uid('current_attempt_id',nullable=True),uid('current_generation_id',nullable=True),js('coverage'),js('diagnostics','[]'),js('error'),
        stamp('expires_at'),stamp('deleted_at',True),stamp('cleaned_at',True),stamp('created_at'),stamp('updated_at'),
        sa.UniqueConstraint('session_id','client_id',name='ux_attachment_client'))
    op.create_index('ix_attachments_session_created','attachments',['session_id','created_at','id'])
    op.create_index('ix_attachments_expiry','attachments',['expires_at','cleaned_at'])
    op.alter_column('tasks','document_id',nullable=True)
    op.add_column('tasks',uid('attachment_id','attachments.id',nullable=True))
    op.create_unique_constraint('ux_tasks_attachment','tasks',['attachment_id'])
    op.create_check_constraint('ck_task_single_source','tasks','(document_id IS NOT NULL AND attachment_id IS NULL) OR (document_id IS NULL AND attachment_id IS NOT NULL)')
    op.create_table('attachment_attempts',uid('id',primary_key=True),uid('attachment_id','attachments.id'),uid('request_id'),
        sa.Column('sequence',sa.Integer(),nullable=False),uid('previous_attempt_id','attachment_attempts.id',True),uid('step_id','task_steps.id',True,unique=True),
        string('parser',32),string('phase',32),js('config_snapshot'),string('config_fingerprint',64),string('remote_batch_id',128,True),
        sa.Column('upload_url',sa.Text()),sa.Column('result_url',sa.Text()),string('remote_state',32,True),sa.Column('retry_count',sa.Integer(),nullable=False),
        stamp('wait_started_at',True),stamp('wait_deadline',True),js('warnings','[]'),js('error'),stamp('created_at'),stamp('updated_at'),
        sa.UniqueConstraint('attachment_id','sequence',name='ux_attachment_attempt_sequence'),sa.UniqueConstraint('attachment_id','request_id',name='ux_attachment_attempt_request'))
    op.create_table('attachment_generations',uid('id',primary_key=True),uid('attachment_id','attachments.id'),uid('attempt_id','attachment_attempts.id',unique=True),
        string('source_hash',64),string('pipeline_version',64),string('status',32),js('coverage'),js('diagnostics','[]'),js('error'),stamp('created_at'),stamp('completed_at',True))
    op.create_table('attachment_artifacts',uid('id',primary_key=True),uid('attachment_id','attachments.id'),uid('attempt_id','attachment_attempts.id'),uid('generation_id','attachment_generations.id',True),
        string('name',512),string('kind',32),string('media_type',128),string('bucket',63),string('object_key',512,unique=True),
        sa.Column('size_bytes',sa.BigInteger(),nullable=False),string('sha256',64),sa.UniqueConstraint('attempt_id','name',name='ux_attachment_artifact_name'))
    op.add_column('messages',js('turn_context'))
    op.add_column('messages',js('source_references','[]'))


def downgrade():
    connection=op.get_bind()
    if connection.scalar(sa.text("SELECT EXISTS (SELECT 1 FROM attachments) OR EXISTS (SELECT 1 FROM messages WHERE turn_context <> '{}'::jsonb OR source_references <> '[]'::jsonb)")):
        raise RuntimeError('Cannot downgrade while attachment or frozen turn context data exists')
    op.drop_column('messages','source_references');op.drop_column('messages','turn_context')
    for table in ('attachment_artifacts','attachment_generations','attachment_attempts'):
        op.drop_table(table)
    op.drop_constraint('ck_task_single_source','tasks',type_='check')
    op.drop_constraint('ux_tasks_attachment','tasks',type_='unique')
    op.drop_column('tasks','attachment_id')
    op.alter_column('tasks','document_id',nullable=False)
    op.drop_table('attachments');op.drop_table('attachment_batches')
