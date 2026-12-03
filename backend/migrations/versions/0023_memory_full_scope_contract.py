"""Nullable field evidence and capture journal; never fabricate legacy proof."""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

revision = '0023_memory_full_scope_contract'
down_revision = '0022_skill_tasks'
branch_labels = depends_on = None


def upgrade():
    value = sa.JSON().with_variant(JSONB(), 'postgresql')
    op.add_column('memory_revision_supports', sa.Column('evidence_map', value, nullable=True))
    op.add_column('memory_jobs', sa.Column('capture_report', value, nullable=True))


def downgrade():
    connection = op.get_bind()
    counts = {}
    for table, column in [('memory_revision_supports', 'evidence_map'),
                          ('memory_jobs', 'capture_report')]:
        counts[column] = connection.scalar(sa.text(
            f"SELECT count(*) FROM {table} WHERE {column} IS NOT NULL AND CAST({column} AS TEXT) != 'null'"))
    # A v2 manifest is also a compatibility boundary even without new rows.
    rows = connection.execute(sa.text('SELECT budget FROM memory_use_manifests'))
    import json
    manifests = 0
    for (budget,) in rows:
        if isinstance(budget, str):
            budget = json.loads(budget)
        if isinstance(budget, dict) and budget.get('schema_version') == 2:
            manifests += 1
    counts['v2_manifests'] = manifests
    if any(counts.values()):
        raise RuntimeError(f'memory_contract_downgrade_refused: {counts}')
    op.drop_column('memory_jobs', 'capture_report')
    op.drop_column('memory_revision_supports', 'evidence_map')
