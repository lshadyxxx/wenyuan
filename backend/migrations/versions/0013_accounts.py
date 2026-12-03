"""Accounts and revocable logins; anonymous ownership is assigned at bootstrap."""
from alembic import op
import sqlalchemy as sa

revision = '0013_accounts'
down_revision = '0012_chat_attachments'
branch_labels = depends_on = None


def upgrade():
    op.create_table('accounts',
        sa.Column('id', sa.Uuid(), primary_key=True),
        sa.Column('username', sa.String(64), nullable=False, unique=True),
        sa.Column('password_hash', sa.String(255), nullable=False),
        sa.Column('role', sa.String(16), nullable=False),
        sa.Column('enabled', sa.Boolean(), nullable=False),
        sa.Column('must_change_password', sa.Boolean(), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False))
    op.create_index('ux_accounts_single_admin', 'accounts', ['role'], unique=True,
        postgresql_where=sa.text("role = 'admin'"), sqlite_where=sa.text("role = 'admin'"))
    op.create_table('login_sessions',
        sa.Column('token_hash', sa.String(64), primary_key=True),
        sa.Column('account_id', sa.Uuid(), sa.ForeignKey('accounts.id'), nullable=False),
        sa.Column('csrf_token', sa.String(64), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('expires_at', sa.DateTime(timezone=True), nullable=False))
    op.create_index('ix_login_sessions_account_id', 'login_sessions', ['account_id'])
    op.create_index('ix_login_sessions_expires_at', 'login_sessions', ['expires_at'])
    op.create_table('login_throttles',
        sa.Column('key', sa.String(64), primary_key=True),
        sa.Column('attempts', sa.Integer(), nullable=False),
        sa.Column('window_started_at', sa.DateTime(timezone=True), nullable=False))
    op.create_index('ix_sessions_principal_updated', 'sessions', ['principal_id', 'updated_at', 'id'])


def downgrade():
    if op.get_bind().scalar(sa.text('SELECT count(*) FROM accounts')):
        raise RuntimeError('Cannot downgrade after accounts exist; restore a coordinated pre-account backup instead.')
    op.drop_index('ix_sessions_principal_updated', table_name='sessions')
    op.drop_table('login_throttles')
    op.drop_table('login_sessions')
    op.drop_table('accounts')
