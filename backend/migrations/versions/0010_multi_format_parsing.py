"""Format metadata, per-document effective routing and upload manifest v2."""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

revision = "0010_multi_format_parsing"
down_revision = "0009_qa_messages"
branch_labels = depends_on = None


def upgrade():
    op.add_column("documents", sa.Column("format", sa.String(16), nullable=False, server_default="pdf"))
    op.alter_column("documents", "page_count", existing_type=sa.Integer(), nullable=True)
    op.alter_column("documents", "media_type", existing_type=sa.String(64), type_=sa.String(128), existing_nullable=False)
    op.add_column("documents", sa.Column("config_snapshot", JSONB(), nullable=True))
    op.add_column("documents", sa.Column("config_fingerprint", sa.String(64), nullable=True))
    op.add_column("upload_batches", sa.Column("parser_overrides", JSONB(), nullable=False, server_default=sa.text("'{}'::jsonb")))
    op.alter_column("upload_batches", "mineru_mode", existing_type=sa.String(16), nullable=True)
    # Copy immutable historical inputs, never recalculate their fingerprints.
    op.execute("UPDATE documents AS d SET config_snapshot = b.config_snapshot, config_fingerprint = b.config_fingerprint FROM upload_batches AS b WHERE b.id = d.batch_id")


def downgrade():
    # The PDF-only schema cannot represent non-PDF documents. Refuse data loss
    # instead of fabricating page counts, formats or an engine mode.
    connection = op.get_bind()
    incompatible = connection.execute(sa.text(
        "SELECT EXISTS (SELECT 1 FROM documents WHERE format <> 'pdf' OR page_count IS NULL OR length(media_type) > 64) OR EXISTS (SELECT 1 FROM upload_batches WHERE mineru_mode IS NULL)"
    )).scalar()
    if incompatible:
        raise RuntimeError("Cannot downgrade to PDF-only schema while non-PDF or mode-less uploads exist")
    op.alter_column("upload_batches", "mineru_mode", existing_type=sa.String(16), nullable=False)
    op.drop_column("upload_batches", "parser_overrides")
    op.drop_column("documents", "config_fingerprint")
    op.drop_column("documents", "config_snapshot")
    op.alter_column("documents", "media_type", existing_type=sa.String(128), type_=sa.String(64), existing_nullable=False)
    op.alter_column("documents", "page_count", existing_type=sa.Integer(), nullable=False)
    op.drop_column("documents", "format")
