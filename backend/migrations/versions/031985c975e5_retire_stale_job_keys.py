"""retire stale job keys

SQLite reuses the id of a deleted last row, so a new scheme document, script or page could
match the finished job of a deleted one and never run (D-078; seen on the owner's machine as a
question paper stuck at "Finished"). This frees every job key whose subject no longer exists,
or is newer than the job, and queues extraction again for scheme documents left waiting.

Revision ID: 031985c975e5
Revises: 0f1c5aa16321
Create Date: 2026-12-05 17:30:00.000000
"""

import json
import re
from collections.abc import Sequence
from datetime import UTC, datetime

import sqlalchemy as sa
from alembic import op

revision: str = "031985c975e5"
down_revision: str | None = "0f1c5aa16321"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Key pattern -> (subject table, whether that table records when each row was created).
_SUBJECTS = [
    (re.compile(r"^scheme:(\d+)$"), "scheme_document", True),
    (re.compile(r"^(?:transcribe|mark):(\d+)$"), "script", True),
    (re.compile(r"^transcribe-page:(\d+):"), "page", False),
    (re.compile(r"^identify-candidate:page:(\d+)$"), "page", False),
    (re.compile(r"^(?:identify-candidate:intake|identify-spare):(\d+)$"), "intake_page", False),
    (re.compile(r"^upload:(\d+)$"), "upload", False),
    (re.compile(r"^roster:(\d+)$"), "roster_import", True),
    (re.compile(r"^export:(\d+)$"), "export", True),
]


def upgrade() -> None:
    connection = op.get_bind()
    created: dict[str, dict[int, str | None]] = {}
    for _, table, dated in _SUBJECTS:
        if table not in created:
            column = "created_at" if dated else "NULL"
            rows = connection.execute(sa.text(f"SELECT id, {column} FROM {table}"))  # noqa: S608
            created[table] = {row[0]: row[1] for row in rows}
    jobs = connection.execute(sa.text("SELECT id, idempotency_key, created_at FROM job")).all()
    for job_id, key, job_created in jobs:
        for pattern, table, dated in _SUBJECTS:
            match = pattern.match(key)
            if not match:
                continue
            subject = int(match.group(1))
            rows = created[table]
            stale = subject not in rows or (
                dated and rows[subject] is not None and str(job_created) < str(rows[subject])
            )
            if stale:
                connection.execute(
                    sa.text("UPDATE job SET idempotency_key = :key WHERE id = :id"),
                    {"key": f"{key}#retired-{job_id}"[-100:], "id": job_id},
                )
            break
    keys = {row[0] for row in connection.execute(sa.text("SELECT idempotency_key FROM job"))}
    now = datetime.now(UTC).replace(tzinfo=None).isoformat(sep=" ")
    waiting = connection.execute(
        sa.text("SELECT id FROM scheme_document WHERE status = 'queued'")
    ).all()
    for (document_id,) in waiting:
        key = f"scheme:{document_id}"
        if key in keys:
            continue
        connection.execute(
            sa.text(
                "INSERT INTO job (type, payload, status, idempotency_key, attempts, "
                "max_attempts, run_after, created_at) VALUES ('extract_scheme', :payload, "
                "'queued', :key, 0, 6, :now, :now)"
            ),
            {"payload": json.dumps({"document_id": document_id}), "key": key, "now": now},
        )


def downgrade() -> None:
    # Retired keys are harmless history; nothing to undo.
    pass
