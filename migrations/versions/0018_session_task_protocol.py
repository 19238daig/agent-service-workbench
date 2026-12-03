"""Pin new conversations to their task protocol. Existing rows keep v1 semantics."""
from alembic import op
import sqlalchemy as sa

revision = '0018_session_task_protocol'
down_revision = '0017_agent_memory'
branch_labels = None
depends_on = None


def upgrade():
    op.add_column('chat_sessions', sa.Column('task_protocol', sa.String(32), nullable=True))


def downgrade():
    connection = op.get_bind()
    has_new_sessions = connection.scalar(sa.text(
        "SELECT EXISTS (SELECT 1 FROM chat_sessions "
        "WHERE task_protocol IS NOT NULL AND task_protocol <> 'finite-tasks-v1')"
    ))
    if has_new_sessions:
        raise RuntimeError('Keep the dual reader while v2 sessions exist. Set NEW_SESSION_TASK_PROTOCOL=finite-tasks-v1 to roll back new traffic.')
    op.drop_column('chat_sessions', 'task_protocol')
