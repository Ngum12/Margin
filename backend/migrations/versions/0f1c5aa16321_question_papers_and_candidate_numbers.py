"""question papers and candidate numbers

Revision ID: 0f1c5aa16321
Revises: d29bb3fa0bd5
Create Date: 2026-12-05 13:13:55.806976
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0f1c5aa16321"
down_revision: str | None = "d29bb3fa0bd5"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_REASONS = (
    "'absent_student', 'spare_sheet', 'script_locked', 'before_first_cover', "
    "'follows_unassigned_cover', 'qr_damaged', 'qr_unreadable', 'qr_conflict', 'qr_not_ours', "
    "'qr_bad_checksum', 'unknown_sheet', 'other_exam', 'duplicate_in_upload', "
    "'already_uploaded', 'returned_by_teacher'"
)
_JOBS = (
    "'identify_spare', 'extract_roster', 'extract_scheme', 'process_upload', "
    "'transcribe_script', 'mark_script', 'transcribe_page', 'export_pdfs', 'export_dataset'"
)


def upgrade() -> None:
    op.create_table(
        "paper_box",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("exam_id", sa.Integer(), nullable=False),
        sa.Column("question_id", sa.Integer(), nullable=False),
        sa.Column("page_number", sa.Integer(), nullable=False),
        sa.Column("kind", sa.String(length=10), nullable=False),
        sa.Column("x_mm", sa.Float(), nullable=False),
        sa.Column("y_mm", sa.Float(), nullable=False),
        sa.Column("width_mm", sa.Float(), nullable=False),
        sa.Column("height_mm", sa.Float(), nullable=False),
        sa.ForeignKeyConstraint(
            ["exam_id"], ["exam.id"], name=op.f("fk_paper_box_exam_id_exam"), ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["question_id"],
            ["question.id"],
            name=op.f("fk_paper_box_question_id_question"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_paper_box")),
    )
    with op.batch_alter_table("paper_box", schema=None) as batch_op:
        batch_op.create_index(batch_op.f("ix_paper_box_exam_id"), ["exam_id"], unique=False)

    with op.batch_alter_table("exam", schema=None) as batch_op:
        batch_op.add_column(sa.Column("paper", sa.JSON(), nullable=False, server_default="{}"))

    with op.batch_alter_table("intake_page", schema=None) as batch_op:
        batch_op.add_column(sa.Column("identification_note", sa.String(length=40), nullable=True))

    with op.batch_alter_table("page", schema=None) as batch_op:
        batch_op.add_column(sa.Column("suggested_student_id", sa.Integer(), nullable=True))
        batch_op.add_column(sa.Column("identification_model", sa.String(length=100), nullable=True))
        batch_op.add_column(sa.Column("identification_note", sa.String(length=40), nullable=True))
        batch_op.create_foreign_key(
            batch_op.f("fk_page_suggested_student_id_student"),
            "student",
            ["suggested_student_id"],
            ["id"],
        )
        batch_op.drop_constraint(op.f("ck_page_unassigned_reason"), type_="check")
        batch_op.create_check_constraint(
            op.f("ck_page_unassigned_reason"),
            f"unassigned_reason IN ({_REASONS}, 'candidate_number')",
        )

    with op.batch_alter_table("job", schema=None) as batch_op:
        batch_op.drop_constraint(op.f("ck_job_job_type"), type_="check")
        batch_op.create_check_constraint(
            op.f("ck_job_job_type"), f"type IN ({_JOBS}, 'identify_candidate')"
        )

    with op.batch_alter_table("question", schema=None) as batch_op:
        batch_op.add_column(
            sa.Column("section", sa.String(length=200), nullable=False, server_default="")
        )
        batch_op.add_column(
            sa.Column("answer_space", sa.String(length=10), nullable=False, server_default="lines")
        )
        batch_op.add_column(
            sa.Column("answer_lines", sa.Integer(), nullable=False, server_default="6")
        )
        batch_op.add_column(sa.Column("figure_path", sa.String(length=500), nullable=True))

    # Existing students get numbers in creation order, per school.
    with op.batch_alter_table("student", schema=None) as batch_op:
        batch_op.add_column(sa.Column("candidate_number", sa.Integer(), nullable=True))
    connection = op.get_bind()
    counters: dict[int, int] = {}
    for student_id, school_id in connection.execute(
        sa.text("SELECT id, school_id FROM student ORDER BY id")
    ):
        counters[school_id] = counters.get(school_id, 0) + 1
        connection.execute(
            sa.text("UPDATE student SET candidate_number = :n WHERE id = :id"),
            {"n": counters[school_id], "id": student_id},
        )
    with op.batch_alter_table("student", schema=None) as batch_op:
        batch_op.alter_column("candidate_number", existing_type=sa.Integer(), nullable=False)
        batch_op.create_unique_constraint(
            batch_op.f("uq_student_school_id_candidate_number"), ["school_id", "candidate_number"]
        )


def downgrade() -> None:
    with op.batch_alter_table("student", schema=None) as batch_op:
        batch_op.drop_constraint(
            batch_op.f("uq_student_school_id_candidate_number"), type_="unique"
        )
        batch_op.drop_column("candidate_number")

    with op.batch_alter_table("question", schema=None) as batch_op:
        batch_op.drop_column("figure_path")
        batch_op.drop_column("answer_lines")
        batch_op.drop_column("answer_space")
        batch_op.drop_column("section")

    op.execute("DELETE FROM job WHERE type = 'identify_candidate'")
    with op.batch_alter_table("job", schema=None) as batch_op:
        batch_op.drop_constraint(op.f("ck_job_job_type"), type_="check")
        batch_op.create_check_constraint(op.f("ck_job_job_type"), f"type IN ({_JOBS})")

    op.execute(
        "UPDATE page SET unassigned_reason = 'spare_sheet' "
        "WHERE unassigned_reason = 'candidate_number'"
    )
    with op.batch_alter_table("page", schema=None) as batch_op:
        batch_op.drop_constraint(op.f("ck_page_unassigned_reason"), type_="check")
        batch_op.create_check_constraint(
            op.f("ck_page_unassigned_reason"), f"unassigned_reason IN ({_REASONS})"
        )
        batch_op.drop_constraint(
            batch_op.f("fk_page_suggested_student_id_student"), type_="foreignkey"
        )
        batch_op.drop_column("identification_note")
        batch_op.drop_column("identification_model")
        batch_op.drop_column("suggested_student_id")

    with op.batch_alter_table("intake_page", schema=None) as batch_op:
        batch_op.drop_column("identification_note")

    with op.batch_alter_table("exam", schema=None) as batch_op:
        batch_op.drop_column("paper")

    with op.batch_alter_table("paper_box", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_paper_box_exam_id"))

    op.drop_table("paper_box")
