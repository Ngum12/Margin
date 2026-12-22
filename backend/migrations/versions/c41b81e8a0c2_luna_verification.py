"""Record the cloud checks behind each proposed point."""

import sqlalchemy as sa
from alembic import op

revision = "c41b81e8a0c2"
down_revision = "82bf1230f10c"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("mark_decision", sa.Column("verification", sa.JSON(), nullable=True))


def downgrade() -> None:
    op.drop_column("mark_decision", "verification")
