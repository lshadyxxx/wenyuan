"""Independent, sequenced parsing attempts for one immutable source document."""
from alembic import op
import sqlalchemy as sa

revision = '0011_parsing_attempt_sequence'
down_revision = '0010_multi_format_parsing'
branch_labels = depends_on = None


def upgrade():
    connection = op.get_bind()
    for constraint in sa.inspect(connection).get_unique_constraints('parsing_attempts'):
        if constraint['column_names'] == ['task_id']:
            op.drop_constraint(constraint['name'], 'parsing_attempts', type_='unique')
    op.add_column('parsing_attempts', sa.Column('sequence', sa.Integer(), nullable=False, server_default='1'))
    op.add_column('parsing_attempts', sa.Column('previous_attempt_id', sa.Uuid(), nullable=True))
    op.add_column('parsing_attempts', sa.Column('step_id', sa.Uuid(), nullable=True))
    op.create_foreign_key('fk_parsing_attempt_previous', 'parsing_attempts', 'parsing_attempts', ['previous_attempt_id'], ['id'])
    op.create_foreign_key('fk_parsing_attempt_step', 'parsing_attempts', 'task_steps', ['step_id'], ['id'])
    op.create_unique_constraint('ux_parsing_attempt_step', 'parsing_attempts', ['step_id'])
    op.create_unique_constraint('ux_parsing_attempt_sequence', 'parsing_attempts', ['document_id', 'sequence'])
    op.add_column('documents', sa.Column('current_parsing_attempt_id', sa.Uuid(), nullable=True))
    op.execute("UPDATE parsing_attempts AS a SET step_id = s.id FROM task_steps AS s WHERE s.task_id = a.task_id AND s.kind = 'parse_document'")
    op.execute('UPDATE documents AS d SET current_parsing_attempt_id = a.id FROM parsing_attempts AS a WHERE a.document_id = d.id')


def downgrade():
    connection = op.get_bind()
    incompatible = connection.execute(sa.text(
        'SELECT EXISTS (SELECT 1 FROM parsing_attempts GROUP BY document_id HAVING count(*) > 1) '
        'OR EXISTS (SELECT 1 FROM parsing_attempts WHERE sequence <> 1 OR previous_attempt_id IS NOT NULL)'
    )).scalar()
    if incompatible:
        raise RuntimeError('Cannot downgrade while multiple parsing attempts or reselection history exist')
    op.drop_column('documents', 'current_parsing_attempt_id')
    op.drop_constraint('ux_parsing_attempt_sequence', 'parsing_attempts', type_='unique')
    op.drop_constraint('ux_parsing_attempt_step', 'parsing_attempts', type_='unique')
    op.drop_constraint('fk_parsing_attempt_step', 'parsing_attempts', type_='foreignkey')
    op.drop_constraint('fk_parsing_attempt_previous', 'parsing_attempts', type_='foreignkey')
    op.drop_column('parsing_attempts', 'step_id')
    op.drop_column('parsing_attempts', 'previous_attempt_id')
    op.drop_column('parsing_attempts', 'sequence')
    op.create_unique_constraint('parsing_attempts_task_id_key', 'parsing_attempts', ['task_id'])
