"""Any API server can follow, stop or take over a run

Revision ID: 0002
Revises: 0001
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "turn_steps",
        sa.Column("turn_id", sa.Uuid(), nullable=False),
        sa.Column("number", sa.Integer(), autoincrement=False, nullable=False),
        sa.Column("step", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["turn_id"], ["turns.id"], name="fk_turn_steps_turn_id_turns", ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("turn_id", "number", name="pk_turn_steps"),
    )
    op.add_column(
        "turns",
        sa.Column(
            "heartbeat_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
    )
    op.add_column(
        "turns",
        sa.Column("stop_requested", sa.Boolean(), server_default=sa.text("false"), nullable=False),
    )
    op.drop_column("turns", "trace_path")


def downgrade() -> None:
    op.add_column("turns", sa.Column("trace_path", sa.Text(), nullable=True))
    op.drop_column("turns", "stop_requested")
    op.drop_column("turns", "heartbeat_at")
    op.drop_table("turn_steps")
