"""A virtual pen run is independent of physical printer receipts."""

import sqlalchemy as sa
from alembic import op

revision = "82bf1230f10c"
down_revision = "7bc46c3a4001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "pen_run",
        sa.Column(
            "script_id",
            sa.Integer(),
            sa.ForeignKey("script.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("confirmed_at", sa.DateTime(), nullable=False),
        sa.Column("reason", sa.String(32), nullable=False),
        sa.Column("plan", sa.JSON(), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("pen_run")
