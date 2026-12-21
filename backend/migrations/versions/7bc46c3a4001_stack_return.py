"""Per-exam opt-in. Existing schools stay in teacher review mode."""

import sqlalchemy as sa
from alembic import op

revision = "7bc46c3a4001"
down_revision = "031985c975e5"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("exam", sa.Column("stack_policy", sa.JSON(), nullable=True))
    op.add_column(
        "script", sa.Column("automatic", sa.Boolean(), nullable=False, server_default=sa.false())
    )


def downgrade() -> None:
    op.drop_column("script", "automatic")
    op.drop_column("exam", "stack_policy")
