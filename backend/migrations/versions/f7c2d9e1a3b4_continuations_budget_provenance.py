"""v10.1: continuation links, reverse-face disposition, decision provenance and the shared
provider budget. Additive only; existing rows keep their meaning (null = not linked,
unresolved, unknown provenance). The budget starts with zero limits: nothing paid can run
until an owner sets a limit outside this migration."""

import sqlalchemy as sa
from alembic import op

revision = "f7c2d9e1a3b4"
down_revision = "e5a1c0d4b7f2"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("answer_sheet", schema=None) as batch_op:
        batch_op.add_column(sa.Column("continues", sa.JSON(), nullable=True))
    with op.batch_alter_table("intake_page", schema=None) as batch_op:
        batch_op.add_column(sa.Column("reverse_of_id", sa.Integer(), nullable=True))
        batch_op.add_column(sa.Column("disposition", sa.String(length=30), nullable=True))
    with op.batch_alter_table("mark_decision", schema=None) as batch_op:
        batch_op.add_column(sa.Column("provenance", sa.String(length=20), nullable=True))
    op.create_table(
        "provider_budget",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("scope", sa.String(length=20), nullable=False),
        sa.Column("request_limit", sa.Integer(), nullable=False),
        sa.Column("usd_micros_limit", sa.BigInteger(), nullable=False),
        sa.Column("requests_used", sa.Integer(), nullable=False),
        sa.Column("usd_micros_reserved", sa.BigInteger(), nullable=False),
        sa.Column("usd_micros_spent", sa.BigInteger(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_provider_budget")),
        sa.UniqueConstraint("scope", name=op.f("uq_provider_budget_scope")),
    )
    op.create_table(
        "provider_request",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("scope", sa.String(length=20), nullable=False),
        sa.Column("run_key", sa.String(length=80), nullable=False),
        sa.Column("purpose", sa.String(length=40), nullable=False),
        sa.Column("model_name", sa.String(length=100), nullable=False),
        sa.Column("model_version", sa.String(length=100), nullable=True),
        sa.Column("provenance", sa.String(length=20), nullable=False),
        sa.Column("script_id", sa.Integer(), nullable=True),
        sa.Column("question_id", sa.Integer(), nullable=True),
        sa.Column("attempt", sa.Integer(), nullable=False),
        sa.Column("images", sa.Integer(), nullable=False),
        sa.Column("max_output_tokens", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("reserved_usd_micros", sa.BigInteger(), nullable=False),
        sa.Column("price_in_micros", sa.BigInteger(), nullable=True),
        sa.Column("price_out_micros", sa.BigInteger(), nullable=True),
        sa.Column("input_tokens", sa.Integer(), nullable=True),
        sa.Column("output_tokens", sa.Integer(), nullable=True),
        sa.Column("cost_usd_micros", sa.BigInteger(), nullable=True),
        sa.Column("error_code", sa.String(length=60), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("settled_at", sa.DateTime(), nullable=True),
        sa.ForeignKeyConstraint(
            ["script_id"], ["script.id"], name=op.f("fk_provider_request_script_id_script")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_provider_request")),
    )
    with op.batch_alter_table("provider_request", schema=None) as batch_op:
        batch_op.create_index(batch_op.f("ix_provider_request_scope"), ["scope"], unique=False)
        batch_op.create_index(batch_op.f("ix_provider_request_run_key"), ["run_key"], unique=False)
        batch_op.create_index(batch_op.f("ix_provider_request_status"), ["status"], unique=False)


def downgrade() -> None:
    with op.batch_alter_table("provider_request", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_provider_request_status"))
        batch_op.drop_index(batch_op.f("ix_provider_request_run_key"))
        batch_op.drop_index(batch_op.f("ix_provider_request_scope"))
    op.drop_table("provider_request")
    op.drop_table("provider_budget")
    with op.batch_alter_table("mark_decision", schema=None) as batch_op:
        batch_op.drop_column("provenance")
    with op.batch_alter_table("intake_page", schema=None) as batch_op:
        batch_op.drop_column("disposition")
        batch_op.drop_column("reverse_of_id")
    with op.batch_alter_table("answer_sheet", schema=None) as batch_op:
        batch_op.drop_column("continues")
