"""Private source files, idempotent upload batches and durable task outbox."""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0002_documents_and_tasks"
down_revision = "0001_knowledge_bases"
branch_labels = None
depends_on = None


def uid(name, target=None, **kw):
    args = [sa.Uuid()]
    if target:
        args.append(sa.ForeignKey(target))
    return sa.Column(name, *args, nullable=False, **kw)


def stamp(name, nullable=False):
    return sa.Column(name, sa.DateTime(timezone=True), nullable=nullable)


def upgrade():
    op.create_table("upload_batches", uid("id", primary_key=True), uid("workspace_id"), uid("knowledge_base_id", "knowledge_bases.id"),
        sa.Column("payload_hash", sa.String(64), nullable=False), sa.Column("mineru_mode", sa.String(16), nullable=False),
        sa.Column("import_overrides", postgresql.JSONB(), nullable=False), sa.Column("config_snapshot", postgresql.JSONB(), nullable=False),
        sa.Column("config_fingerprint", sa.String(64), nullable=False), sa.Column("kb_config_version", sa.Integer(), nullable=False), stamp("created_at"))
    op.create_table("documents", uid("id", primary_key=True), uid("workspace_id"), uid("knowledge_base_id", "knowledge_bases.id"),
        uid("batch_id", "upload_batches.id"), sa.Column("filename", sa.String(255), nullable=False),
        sa.Column("media_type", sa.String(64), nullable=False), sa.Column("size_bytes", sa.BigInteger(), nullable=False),
        sa.Column("sha256", sa.String(64), nullable=False), sa.Column("page_count", sa.Integer(), nullable=False), stamp("created_at"))
    for suffix, columns in [("created", ["knowledge_base_id", "created_at"]), ("sha256", ["knowledge_base_id", "sha256"]), ("filename", ["knowledge_base_id", "filename"])]:
        op.create_index("ix_documents_kb_" + suffix, "documents", columns)
    op.create_table("source_files", uid("id", primary_key=True), uid("document_id", "documents.id", unique=True),
        sa.Column("bucket", sa.String(63), nullable=False), sa.Column("object_key", sa.String(512), nullable=False, unique=True), stamp("created_at"))
    op.create_table("tasks", uid("id", primary_key=True), uid("document_id", "documents.id", unique=True),
        sa.Column("status", sa.String(32), nullable=False), sa.Column("stage", sa.String(64), nullable=False),
        sa.Column("error_code", sa.String(64)), sa.Column("error_message", sa.String(512)),
        sa.Column("received_files", sa.Integer(), nullable=False), sa.Column("parsed_pages", sa.Integer()),
        sa.Column("config_snapshot", postgresql.JSONB()), sa.Column("config_fingerprint", sa.String(64)),
        stamp("created_at"), stamp("updated_at"), stamp("started_at", nullable=True))
    op.create_table("task_steps", uid("id", primary_key=True), uid("task_id", "tasks.id"),
        sa.Column("kind", sa.String(32), nullable=False), sa.Column("status", sa.String(32), nullable=False),
        sa.Column("owner", sa.String(64)), sa.Column("lease_epoch", sa.Integer(), nullable=False),
        stamp("lease_until", nullable=True), stamp("heartbeat_at", nullable=True),
        sa.UniqueConstraint("task_id", "kind", name="ux_task_steps_business_key"))
    op.create_table("task_outbox", uid("id", primary_key=True), uid("step_id", "task_steps.id"),
        sa.Column("dispatch_no", sa.Integer(), nullable=False), sa.Column("attempts", sa.Integer(), nullable=False),
        stamp("available_at"), stamp("published_at", nullable=True), sa.Column("last_error_code", sa.String(64)),
        sa.UniqueConstraint("step_id", "dispatch_no", name="ux_outbox_step_dispatch"))
    op.create_index("ix_outbox_pending", "task_outbox", ["available_at"], postgresql_where=sa.text("published_at IS NULL"))


def downgrade():
    for table in ["task_outbox", "task_steps", "tasks", "source_files", "documents", "upload_batches"]:
        op.drop_table(table)
