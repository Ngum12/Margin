"""Teacher-approved guide revisions (v10). Creates no revision and no approval for existing
exams: a legacy exam needs an explicit teacher approval before grading continues (V10-G3)."""

import sqlalchemy as sa
from alembic import op

revision = "e5a1c0d4b7f2"
down_revision = "c41b81e8a0c2"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "guide_revision",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("exam_id", sa.Integer(), nullable=False),
        sa.Column("number", sa.Integer(), nullable=False),
        sa.Column("source", sa.String(length=20), nullable=False),
        sa.Column("content", sa.JSON(), nullable=False),
        sa.Column("digest", sa.String(length=64), nullable=False),
        sa.Column("created_by_id", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("approved_by_id", sa.Integer(), nullable=True),
        sa.Column("approved_at", sa.DateTime(), nullable=True),
        sa.Column("superseded_at", sa.DateTime(), nullable=True),
        sa.ForeignKeyConstraint(
            ["exam_id"],
            ["exam.id"],
            name=op.f("fk_guide_revision_exam_id_exam"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["created_by_id"], ["user.id"], name=op.f("fk_guide_revision_created_by_id_user")
        ),
        sa.ForeignKeyConstraint(
            ["approved_by_id"], ["user.id"], name=op.f("fk_guide_revision_approved_by_id_user")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_guide_revision")),
        sa.UniqueConstraint("exam_id", "number", name=op.f("uq_guide_revision_exam_id_number")),
    )
    with op.batch_alter_table("guide_revision", schema=None) as batch_op:
        batch_op.create_index(batch_op.f("ix_guide_revision_exam_id"), ["exam_id"], unique=False)
    op.add_column("exam", sa.Column("approved_guide_revision_id", sa.Integer(), nullable=True))
    with op.batch_alter_table("exam", schema=None) as batch_op:
        # Existing exams keep printing only the teacher's own notes.
        batch_op.add_column(
            sa.Column(
                "comment_mode", sa.String(length=20), nullable=False, server_default="teacher_only"
            )
        )
    with op.batch_alter_table("mark_decision", schema=None) as batch_op:
        batch_op.add_column(sa.Column("guide_revision_id", sa.Integer(), nullable=True))
        batch_op.create_index(
            batch_op.f("ix_mark_decision_guide_revision_id"), ["guide_revision_id"], unique=False
        )


def downgrade() -> None:
    with op.batch_alter_table("mark_decision", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_mark_decision_guide_revision_id"))
        batch_op.drop_column("guide_revision_id")
    with op.batch_alter_table("exam", schema=None) as batch_op:
        batch_op.drop_column("comment_mode")
        batch_op.drop_column("approved_guide_revision_id")
    with op.batch_alter_table("guide_revision", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_guide_revision_exam_id"))
    op.drop_table("guide_revision")
