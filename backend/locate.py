"""Optional location pass on the six confirmed practice papers. Does not change grades."""

from dataclasses import replace

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.ai.openai_client import OpenAIClient
from app.config import Settings, get_settings
from app.db.models import Exam, School, Script, ScriptStatus
from app.db.models.hardware import PenRun
from app.db.session import make_engine, make_sessionmaker
from app.services import ai_marking, audit, budget, decisions, stacks, vision
from practice import IDS, LABELS, ROOT


def locate(db: Session, cfg: Settings) -> None:
    school = db.scalars(select(School)).one()
    exam = db.scalars(select(Exam)).one()
    scripts = list(db.scalars(select(Script).order_by(Script.id)))
    if (
        school.name != "Margin practice"
        or exam.title != "Chemistry | Six practice papers"
        or exam.released_at
        or not vision.direct_named(cfg, exam)
        or [q.label for q in exam.questions] != LABELS
        or sorted(s.student.display_name or "" for s in scripts) != ["Paper " + c for c in IDS]
        or any(s.status != ScriptStatus.CONFIRMED for s in scripts)
    ):
        raise SystemExit("Use only an unreleased, fully confirmed six-paper practice copy.")
    state = budget.cloud_state(db, cfg)
    if state != "ready":
        raise SystemExit(
            f"Cloud marking cannot send requests now ({state}). Nothing was sent. Start the "
            "dashboard with Start-Margin.cmd, open Settings, AI Model & Spending, and authorise "
            "an amount. Then run this again."
        )
    client = OpenAIClient(cfg)
    spec = ai_marking.exam_spec(exam, "cm_gce_ol", visual=True)
    for script in scripts:
        rows = decisions.current_decisions(db, [script.id])
        for q, qs in zip(exam.questions, spec.questions, strict=True):
            if q.id != qs.id or q.figure_path:
                raise SystemExit("Unexpected practice guide.")
            eligible = {
                p.id: d
                for p in qs.points
                if (d := rows.get((script.id, p.id)))
                and stacks.verified(d)
                and d.model_name == client.name
                and d.final_half_marks == d.proposed_half_marks
                and d.final_category == d.error_category
                and not (d.verification or {}).get("located")
                and not (d.verification or {}).get("anchor")
            }
            if not eligible:
                continue
            print(f"Checking {script.student.display_name} {q.label}", flush=True)
            # Blind rechecks. No stored score, teacher choice or name goes in the prompt.
            result = vision.assess(
                db, cfg, script, q, replace(spec, questions=(qs,)), client.model, client
            )
            count = 0
            for pt in result.questions[0].points:
                row = eligible.get(pt.point_id)
                if row is None:
                    continue
                trace = dict(row.verification or {})
                trace["located"] = result.model.version
                anchor = (pt.verification or {}).get("anchor")
                if (
                    anchor
                    and pt.awarded_marks * 2 == row.final_half_marks
                    and pt.error_category == row.final_category
                ):
                    trace["anchor"] = anchor
                    count += 1
                row.verification = trace
            previous = db.get(PenRun, script.id)
            if previous:
                db.delete(previous)
            audit.record(
                db,
                actor=None,
                entity_type="script",
                entity_id=script.id,
                action="practice_pen_locations",
                new_value={"question": q.id, "anchors": count},
            )
            db.commit()
    print("Location pass complete. Grades unchanged. Open Scans to watch the virtual pen.")


if __name__ == "__main__":
    settings = get_settings()
    if settings.data_dir != ROOT / "practice-data" or settings.database_url:
        raise SystemExit("Practice directory required.")
    with make_sessionmaker(make_engine(settings))() as session:
        locate(session, settings)
