"""Persist per-turn reservations and business tool outcomes."""
from alembic import op
import sqlalchemy as sa

revision = '0019_usage_and_tool_ledger'
down_revision = '0018_session_task_protocol'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        'model_budget_attempts',
        sa.Column('id', sa.String(32), primary_key=True),
        sa.Column('turn_id', sa.String(32), sa.ForeignKey('chat_turns.id', ondelete='CASCADE'), nullable=False),
        sa.Column('run_id', sa.String(32), sa.ForeignKey('execution_runs.id', ondelete='CASCADE'), nullable=False),
        sa.Column('state', sa.String(16), nullable=False),
        sa.Column('estimate_basis', sa.String(32), nullable=False),
        sa.Column('estimated_input', sa.Integer(), nullable=False),
        sa.Column('output_limit', sa.Integer(), nullable=False),
        sa.Column('charged_tokens', sa.BigInteger(), nullable=False),
        sa.Column('overage_tokens', sa.BigInteger(), nullable=False),
        sa.Column('reported_input', sa.BigInteger()),
        sa.Column('reported_output', sa.BigInteger()),
        sa.Column('reported_total', sa.BigInteger()),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("state IN ('reserved','dispatched','settled','unverified','released')", name='ck_budget_attempt_state'),
        sa.CheckConstraint('estimated_input > 0 AND output_limit > 0 AND charged_tokens >= 0 AND overage_tokens >= 0', name='ck_budget_attempt_usage'),
    )
    op.create_index('ix_budget_attempt_turn', 'model_budget_attempts', ['turn_id'])
    op.create_index('ix_budget_attempt_run', 'model_budget_attempts', ['run_id'])
    op.create_table(
        'tool_call_records',
        sa.Column('id', sa.String(32), primary_key=True),
        sa.Column('request_id', sa.String(32), nullable=False),
        sa.Column('run_id', sa.String(32), sa.ForeignKey('execution_runs.id', ondelete='SET NULL')),
        sa.Column('action_id', sa.String(64)),
        sa.Column('operation', sa.String(32), nullable=False),
        sa.Column('phase', sa.String(16), nullable=False),
        sa.Column('outcome', sa.String(16), nullable=False),
        sa.Column('reason_code', sa.String(64)),
        sa.Column('duration_ms', sa.Numeric(14, 3), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("phase IN ('read','preflight','execution')", name='ck_tool_call_phase'),
        sa.CheckConstraint("outcome IN ('hit','empty','validated','denied','failed','committed','replayed')", name='ck_tool_call_outcome'),
    )
    op.create_index('ix_tool_call_recent', 'tool_call_records', ['created_at'])
    op.create_index('ix_tool_call_run', 'tool_call_records', ['run_id'])


def downgrade():
    for table in ('model_budget_attempts', 'tool_call_records'):
        if op.get_bind().scalar(sa.text(f'SELECT EXISTS (SELECT 1 FROM {table})')):
            raise RuntimeError('Preserve usage and tool audit records through an application rollback')
    op.drop_table('tool_call_records')
    op.drop_table('model_budget_attempts')
