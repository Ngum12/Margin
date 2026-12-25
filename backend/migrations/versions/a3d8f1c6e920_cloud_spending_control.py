"""v10.2: pause and approval of the cloud budget, and paid replies kept until their question is
stored. Additive only. Limits are not touched: an installation without an authorised amount
stays at zero."""

import sqlalchemy as sa
from alembic import op

revision = "a3d8f1c6e920"
down_revision = "f7c2d9e1a3b4"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("provider_budget", schema=None) as batch_op:
        batch_op.add_column(
            sa.Column("paused", sa.Boolean(), nullable=False, server_default=sa.false())
        )
        batch_op.add_column(sa.Column("approved_model", sa.String(length=100), nullable=True))
        batch_op.add_column(sa.Column("approved_price_in", sa.BigInteger(), nullable=True))
        batch_op.add_column(sa.Column("approved_price_out", sa.BigInteger(), nullable=True))
    op.create_table(
        "provider_reply",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("script_id", sa.Integer(), nullable=False),
        sa.Column("run_key", sa.String(length=80), nullable=False),
        sa.Column("question_id", sa.Integer(), nullable=False),
        sa.Column("purpose", sa.String(length=40), nullable=False),
        sa.Column("ordinal", sa.Integer(), nullable=False),
        sa.Column("request_hash", sa.String(length=64), nullable=False),
        sa.Column("model_version", sa.String(length=100), nullable=False),
        sa.Column("reply", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_provider_reply")),
        sa.UniqueConstraint(
            "run_key",
            "question_id",
            "purpose",
            "ordinal",
            name=op.f("uq_provider_reply_run_key_question_id_purpose_ordinal"),
        ),
    )
    with op.batch_alter_table("provider_reply", schema=None) as batch_op:
        batch_op.create_index(batch_op.f("ix_provider_reply_script_id"), ["script_id"])


def downgrade() -> None:
    with op.batch_alter_table("provider_reply", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_provider_reply_script_id"))
    op.drop_table("provider_reply")
    with op.batch_alter_table("provider_budget", schema=None) as batch_op:
        batch_op.drop_column("approved_price_out")
        batch_op.drop_column("approved_price_in")
        batch_op.drop_column("approved_model")
        batch_op.drop_column("paused")
