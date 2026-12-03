"""Versioned saved-result processing with compatible historical draft IDs."""
import hashlib
import json
from uuid import uuid5, UUID
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

revision = '0004_processing_generations'
down_revision = '0003_parsing_drafts'
branch_labels = depends_on = None

def uid(name,target=None,nullable=False,**kwargs):
    return sa.Column(name,sa.Uuid(),*([sa.ForeignKey(target)] if target else []),nullable=nullable,**kwargs)

def col(name,type_,nullable=False,**kwargs):
    return sa.Column(name,type_,nullable=nullable,**kwargs)

def upgrade():
    op.alter_column('task_steps','kind',existing_type=sa.String(32),type_=sa.String(64))
    op.create_table('processing_generations',uid('id',primary_key=True),col('identity',sa.String(64),unique=True),
        uid('document_id','documents.id'),uid('attempt_id','parsing_attempts.id'),uid('step_id','task_steps.id',True,unique=True),
        col('pipeline_version',sa.String(64)),col('input_sha256',sa.String(64)),col('config_fingerprint',sa.String(64)),
        col('config_snapshot',JSONB()),col('status',sa.String(32)),col('error_code',sa.String(64),True),
        col('warnings',JSONB()),col('resources',JSONB()),col('diagnostics',JSONB()),
        uid('processed_artifact_id','parsing_artifacts.id',True),col('created_at',sa.DateTime(timezone=True)),col('completed_at',sa.DateTime(timezone=True),True))
    op.create_index('ix_processing_generations_document_id','processing_generations',['document_id'])
    op.create_table('generation_resources',uid('id',primary_key=True),uid('generation_id','processing_generations.id'),
        uid('artifact_id','parsing_artifacts.id'),col('media_type',sa.String(100)),col('width',sa.Integer()),col('height',sa.Integer()),
        sa.UniqueConstraint('generation_id','artifact_id',name='ux_generation_resource_artifact'))
    # Discover the old generated constraint name rather than depend on the
    # database naming convention; only the attempt uniqueness is removed.
    for constraint in sa.inspect(op.get_bind()).get_unique_constraints('draft_sets'):
        if constraint['column_names'] == ['attempt_id']:
            op.drop_constraint(constraint['name'],'draft_sets',type_='unique')
    op.add_column('draft_sets',uid('generation_id',nullable=True))
    op.create_foreign_key('fk_draft_generation','draft_sets','processing_generations',['generation_id'],['id'])
    op.create_unique_constraint('ux_draft_generation','draft_sets',['generation_id'])
    op.add_column('documents',uid('current_draft_set_id',nullable=True))
    op.add_column('documents',uid('processing_generation_id',nullable=True))
    connection = op.get_bind()
    metadata = sa.MetaData()
    generations = sa.Table('processing_generations',metadata,autoload_with=connection)
    drafts = sa.Table('draft_sets',metadata,autoload_with=connection)
    docs = sa.Table('documents',metadata,autoload_with=connection)
    query = sa.text('''SELECT d.id,d.attempt_id,d.document_id,d.warnings,d.diagnostics,d.created_at,
        a.config_snapshot,r.sha256,r.id AS artifact_id FROM draft_sets d
        JOIN parsing_attempts a ON a.id=d.attempt_id
        LEFT JOIN parsing_artifacts r ON r.attempt_id=a.id AND r.name='__raw_result.zip'
        ORDER BY d.created_at,d.id''')
    for row in connection.execute(query).mappings().all():
        generation_id = uuid5(UUID(str(row['id'])),'legacy-processing-generation')
        config = row['config_snapshot'].get('chunking',{})
        digest = row['sha256'] or '0'*64
        fingerprint = hashlib.sha256(json.dumps(config,sort_keys=True,separators=(',',':'),ensure_ascii=False).encode()).hexdigest()
        identity = hashlib.sha256(f"legacy:{row['attempt_id']}:{row['id']}:{digest}".encode()).hexdigest()
        connection.execute(generations.insert().values(id=generation_id,identity=identity,document_id=row['document_id'],attempt_id=row['attempt_id'],
            pipeline_version='legacy-result-v0',input_sha256=digest,config_fingerprint=fingerprint,config_snapshot=config,
            status='completed',warnings=row['warnings'],resources=[],diagnostics=row['diagnostics'],created_at=row['created_at'],completed_at=row['created_at']))
        connection.execute(drafts.update().where(drafts.c.id==row['id']).values(generation_id=generation_id))
        connection.execute(docs.update().where(docs.c.id==row['document_id']).values(current_draft_set_id=row['id'],processing_generation_id=generation_id))

def downgrade():
    # Downgrading multi-generation data would silently discard history. Fail
    # closed; restore a pre-migration backup for an intentional rollback.
    raise RuntimeError('Versioned drafts require a pre-migration backup to downgrade safely')
