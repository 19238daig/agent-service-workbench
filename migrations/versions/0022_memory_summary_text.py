"""Add optional natural-language summary text to memory summaries.

Rollback keeps existing structured metadata; the added column is nullable so old
rows remain valid. No existing data is rewritten.
"""
from alembic import op
import sqlalchemy as sa

revision = '0022_memory_summary_text'
down_revision = '0021_answer_feedback'
branch_labels = None
depends_on = None


def upgrade():
    op.add_column('memory_summaries', sa.Column('summary_text', sa.String(600), nullable=True))
    op.create_check_constraint('ck_memory_summary_length', 'memory_summaries',
                               'summary_text IS NULL OR length(summary_text) <= 600')


def downgrade():
    raise RuntimeError('Preserve memory summary audit data; stop writing summary_text instead of dropping the column')
