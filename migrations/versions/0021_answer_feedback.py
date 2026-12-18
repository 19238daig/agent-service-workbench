"""Owner-scoped answer feedback for evaluation and product improvement.

Feedback only enters a reviewable candidate pool; it never modifies frozen
evaluation manifests, labels or test splits.
"""
from alembic import op
import sqlalchemy as sa

revision = '0021_answer_feedback'
down_revision = '0020_wiki_core'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table('answer_feedback',
        sa.Column('id', sa.String(32), primary_key=True),
        sa.Column('user_id', sa.String(128), sa.ForeignKey('users.id'), nullable=False),
        sa.Column('run_id', sa.String(32), nullable=False),
        sa.Column('session_id', sa.String(128), nullable=True),
        sa.Column('message_id', sa.String(64), nullable=True),
        sa.Column('rating', sa.String(8), nullable=False),
        sa.Column('reasons_json', sa.JSON(), nullable=False),
        sa.Column('comment', sa.String(500), nullable=False, server_default=''),
        sa.Column('intent', sa.String(64), nullable=True),
        sa.Column('has_citations', sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column('prompt_versions', sa.JSON(), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint('user_id', 'run_id', name='uq_feedback_user_run'),
        sa.CheckConstraint("rating IN ('up','down')", name='ck_feedback_rating'),
        sa.CheckConstraint('length(comment) <= 500', name='ck_feedback_comment_length'))
    op.create_index('ix_answer_feedback_user_id', 'answer_feedback', ['user_id'])
    op.create_index('ix_answer_feedback_run_id', 'answer_feedback', ['run_id'])
    op.create_index('ix_feedback_created_at', 'answer_feedback', ['created_at'])


def downgrade():
    raise RuntimeError('Preserve answer feedback records; disable the feedback endpoint instead of dropping audit data')
