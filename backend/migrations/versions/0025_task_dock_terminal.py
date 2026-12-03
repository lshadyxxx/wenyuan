"""Retain ended cards and evict from the dock without deleting task history."""
from alembic import op
import sqlalchemy as sa
from uuid import UUID

revision = '0025_task_dock_terminal'
down_revision = '0024_conversational_sop_runtime'
branch_labels = depends_on = None


def upgrade():
    op.add_column('skill_tasks', sa.Column('ended_at', sa.DateTime(timezone=True), nullable=True))
    op.add_column('skill_tasks', sa.Column('dock_hidden_at', sa.DateTime(timezone=True), nullable=True))
    # Only completed executions are reclassified. Pending forms, pause state,
    # in-flight runs and durable resume commands must remain resumable.
    bind = op.get_bind()
    metadata = sa.MetaData()
    tasks = sa.Table('skill_tasks', metadata, autoload_with=bind)
    messages = sa.Table('messages', metadata, autoload_with=bind)
    interactions = sa.Table('skill_interactions', metadata, autoload_with=bind)
    commands = sa.Table('skill_commands', metadata, autoload_with=bind)
    sessions = sa.Table('sessions', metadata, autoload_with=bind)
    finished = sa.select(messages.c.updated_at).where(messages.c.id == tasks.c.last_run_id,
        messages.c.run_state.in_(('succeeded', 'failed', 'cancelled', 'interrupted'))).scalar_subquery()
    live_form = sa.exists().where(interactions.c.task_id == tasks.c.id,
        interactions.c.status == 'pending', interactions.c.task_version == tasks.c.version,
        interactions.c.expires_at > sa.func.now())
    resuming = sa.exists().where(commands.c.task_id == tasks.c.id, commands.c.status == 'completed',
        commands.c.result['resume_dispatch'].as_string() == 'pending')
    bind.execute(tasks.update().where(tasks.c.status == 'ready', finished.is_not(None),
        ~live_form, ~resuming).values(status='ended', ended_at=finished))
    ended_ids = {str(UUID(str(value))) for value in bind.scalars(sa.select(tasks.c.id).where(tasks.c.status == 'ended'))}
    for session in bind.execute(sa.select(sessions.c.id, sessions.c.last_request_state)).mappings():
        state = dict(session['last_request_state'] or {})
        if state.get('skill_task_id') in ended_ids:
            state.pop('skill_task_id', None)
            state.pop('skill_id', None)
            state['skill_selection_revision'] = state.get('skill_selection_revision', 0) + 1
            bind.execute(sessions.update().where(sessions.c.id == session['id']).values(last_request_state=state))


def downgrade():
    bind = op.get_bind()
    if bind.scalar(sa.text('SELECT count(*) FROM skill_tasks WHERE dock_hidden_at IS NOT NULL')):
        raise RuntimeError('Dock retention history must be retained; cannot downgrade hidden tasks.')
    op.execute(sa.text("UPDATE skill_tasks SET status = 'ready' WHERE status = 'ended'"))
    op.drop_column('skill_tasks', 'dock_hidden_at')
    op.drop_column('skill_tasks', 'ended_at')
