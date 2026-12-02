"""Add the owner-scoped memory ledger and its rebuildable views."""
from alembic import op
import sqlalchemy as sa

revision = '0017_agent_memory'
down_revision = '0016_self_service'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        'memory_events',
        sa.Column('id', sa.String(32), primary_key=True),
        sa.Column('user_id', sa.String(128), sa.ForeignKey('users.id'), nullable=False),
        sa.Column('event_key', sa.String(128), nullable=False),
        sa.Column('kind', sa.String(32), nullable=False),
        sa.Column('fact_key', sa.String(40)),
        sa.Column('source_ref', sa.String(128), nullable=False),
        sa.Column('supersedes_event_id', sa.String(32), sa.ForeignKey('memory_events.id')),
        sa.Column('valid_from', sa.Date()),
        sa.Column('recorded_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('payload', sa.JSON(), nullable=False),
        sa.UniqueConstraint('user_id', 'event_key', name='uq_memory_event_owner_key'),
    )
    op.create_index('ix_memory_events_owner_recorded', 'memory_events', ['user_id', 'recorded_at'])
    op.create_table(
        'memory_profile_versions',
        sa.Column('event_id', sa.String(32), sa.ForeignKey('memory_events.id', ondelete='CASCADE'), primary_key=True),
        sa.Column('user_id', sa.String(128), sa.ForeignKey('users.id'), nullable=False),
        sa.Column('field', sa.String(40), nullable=False),
        sa.Column('version', sa.Integer(), nullable=False),
        sa.Column('value', sa.String(40)),
        sa.Column('valid_from', sa.Date(), nullable=False),
        sa.Column('recorded_at', sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint('user_id', 'field', 'version', name='uq_memory_profile_version'),
    )
    op.create_index('ix_memory_profile_effective', 'memory_profile_versions', ['user_id', 'field', 'valid_from', 'version'])
    op.create_table(
        'memory_summaries',
        sa.Column('event_id', sa.String(32), sa.ForeignKey('memory_events.id', ondelete='CASCADE'), primary_key=True),
        sa.Column('user_id', sa.String(128), sa.ForeignKey('users.id'), nullable=False),
        sa.Column('session_id', sa.String(128), sa.ForeignKey('chat_sessions.id'), nullable=False),
        sa.Column('topic', sa.String(32), nullable=False),
        sa.Column('status', sa.String(32), nullable=False),
        sa.Column('ticket_id', sa.String(64)),
        sa.Column('recorded_at', sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index('ix_memory_summaries_owner_topic', 'memory_summaries', ['user_id', 'topic', 'recorded_at'])


def downgrade():
    raise RuntimeError('Archive Agent memory before an explicit downgrade')
