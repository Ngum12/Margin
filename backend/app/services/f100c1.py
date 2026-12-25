"""Background virtual pen. One immutable result per current confirmation, independent of IPP."""

import hashlib
import logging
from pathlib import Path

from sqlalchemy import and_, or_, select
from sqlalchemy.orm import Session, sessionmaker

from app.config import Settings
from app.db.models import AnswerSheet, Exam, Script, ScriptStatus, User
from app.db.models.hardware import PenRun
from app.errors import ConflictError
from app.redpen.layout import Mark
from app.redpen.plotter import Item, PenHoldError, Surface, check, score, sign, stored
from app.redpen.stroke_font import FONT_VERSION, drawable, lettering, text_width
from app.schemas.review import ReviewPointOut, ReviewQuestionOut, ScriptReviewOut
from app.services import audit, feedback_comments, pen_position
from app.services.access import get_visible_script, visible_exams
from app.services.answer_sheets import readiness
from app.services.red_pen import script_red_pen, upright_image
from app.services.review import script_review
from app.services.roster import eligible_student


def _evidence(text: str) -> str:
    """A digest, never the transcript: the plan holds no answer text or identity."""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def symbols(
    surface: Surface,
    q: ReviewQuestionOut,
    marks: list[Mark],
    anchor: Mark,
    end: float,
    suppressed: list[Item] | None = None,
) -> tuple[list[Item], int]:
    """Signs for one question. v9: every sign records its criterion, decision, status,
    evidence digest, intended centre, placement and the planner's reason; every sign that is
    withheld is recorded in ``suppressed`` with its reason (pen up, nothing drawn)."""
    x, y = anchor.x * 210 - 5, anchor.y * 297
    check(q.points and anchor.text == f"{q.final_total}/{q.max_marks}")
    check(sum(p.max_marks for p in q.points) == q.max_marks)
    number = score(surface, q.label, anchor.text, x, y, end)
    result = []
    omitted = 0
    earned = 0
    held = suppressed if suppressed is not None else []

    def record(p: ReviewPointOut, kind: str, reason: str) -> None:
        held.append(
            {
                "point": p.id,
                "decision": p.decision_id,
                "criterion": p.position + 1,
                "sign": kind,
                "reason": reason,
            }
        )

    for p in q.points:
        n, full = p.final_marks, p.max_marks
        if not isinstance(n, int) or not isinstance(full, int) or not 0 <= n <= full or full <= 0:
            raise PenHoldError("penCheck")
        matches = [m for m in marks if m.point_id == p.id and m.question_id == q.id]
        check(p.decision_id and len(matches) == 1)
        raw = matches[0]
        check(raw.kind == ("tick" if n == full else "cross" if n == 0 else "partial"))
        check(raw.kind != "partial" or raw.text == f"{n}/{full}")
        earned += n
        if raw.placement in ("detail", "margin") and full == 1 and p.verification:
            # Exactly the same centre as the marked PDF. Never move a cross to the
            # next available answer line. An unsafe cross is omitted.
            kind = raw.kind
            local = raw.placement == "detail"
            allowed = not local or (
                raw.evidence_aligned
                and p.verification.status == "verified"
                and p.proposed_marks == n
                and p.final_category == p.error_category
                and (p.confidence or 0) >= 0.95
                and bool(p.evidence.strip())
                and (
                    kind == "tick"
                    or p.final_category in ("conceptual_error", "language_expression")
                )
            )
            centre = raw.x * 210 + pen_position.HALF[kind], raw.y * 297
            placed = surface.place(kind, q.label, "", [centre]) if allowed else None
            if not placed:
                if kind == "cross":
                    omitted += 1
                    record(p, kind, "unsafe_detail" if not allowed else "no_space")
                    continue
                raise PenHoldError("penSpace")
            result.append(
                {
                    **placed,
                    "point": p.id,
                    "decision": p.decision_id,
                    "placement": raw.placement,
                    "criterion": p.position + 1,
                    "sign": kind,
                    "reason": raw.reason or raw.placement,
                    "status": p.verification.status,
                    "evidence": _evidence(p.evidence),
                    "target": [round(centre[0], 2), round(centre[1], 2)],
                }
            )
            continue
        for _ in range(n):
            tick = sign(surface, q.label, "tick", raw.x * 210 + 2.4, raw.y * 297, x, y, end)
            if tick is None:
                raise PenHoldError("penSpace")
            result.append({**tick, "point": p.id, "decision": p.decision_id})
        if n < full:
            solo = not any(
                m is not raw
                and m.question_id == q.id
                and m.point_id is not None
                and abs(m.y - raw.y) * 297 < 4
                for m in marks
            )
            exact = (
                raw.kind == "cross"
                and raw.evidence_aligned
                and solo
                and not q.visual
                and p.proposed_marks == n
                and p.final_category in ("conceptual_error", "language_expression")
                and p.evidence.strip()
                and (p.confidence or 0) >= 0.95
            )
            cross = (
                sign(surface, q.label, "cross", raw.x * 210 + 2.4, raw.y * 297, x, y, end)
                if exact
                else None
            )
            if cross:
                result.append(
                    {
                        **cross,
                        "point": p.id,
                        "decision": p.decision_id,
                        "placement": raw.placement or "line",
                        "criterion": p.position + 1,
                        "sign": "cross",
                        "reason": raw.reason or raw.placement or "line",
                    }
                )
            else:
                omitted += 1
                record(p, "cross", "not_exact" if not exact else "no_space")
    check(earned == q.final_total and earned <= q.max_marks)
    return [*result, number], omitted


# v10: why each deduction was or was not drawn, in separate categories. A localisation error
# needs reference coordinates, which only the external frozen scorer holds: a plan never
# claims one.
_NO_SAFE = {"no_space", "unsafe_detail"}


def placement_report(pages: list[Item], suppressed: list[Item]) -> Item:
    drawn = [
        item
        for page in pages
        for item in page["items"]
        if item.get("kind") == "cross" and item.get("point") is not None
    ]
    held = [h for h in suppressed if h.get("sign") == "cross"]
    detail = sum(i.get("placement") == "detail" for i in drawn)
    margin = sum(i.get("placement") == "margin" for i in drawn)
    return {
        "deductions": len(drawn) + len(held),
        "detail": detail,
        "margin": margin,
        "beside_answer": len(drawn) - detail - margin,
        "no_safe_location": sum(h["reason"] in _NO_SAFE for h in held),
        "no_reference": sum(h["reason"] not in _NO_SAFE for h in held),
        "localisation_error": None,
    }


def guard(view: ScriptReviewOut) -> None:
    check(
        view.locked
        and view.script.status == ScriptStatus.CONFIRMED
        and view.script.confirmed_at
        and not view.script.manual_reason
        and not view.test_model
        and not view.marked_on_earlier_text
    )
    check(view.questions and view.totals.total_points == view.totals.decided_points > 0)
    check(sum(q.final_total or 0 for q in view.questions) == view.totals.final_total)
    check(sum(q.max_marks for q in view.questions) == view.totals.max_total)
    check(0 < len(view.pages) <= 30 and len({p.id for p in view.pages}) == len(view.pages))
    for p in view.pages:
        check(
            not (p.rotated_after_transcription or p.retranscribe_pending or p.edited_after_marking)
            and p.rotation in (0, 90, 180, 270),
            "penChanged",
        )


def digest(path: Path) -> str:
    with path.open("rb") as source:
        return hashlib.file_digest(source, "sha256").hexdigest()


# v2 (v10): teacher comments are planned, the guide revision and comment mode are bound to the
# plan. A v1 plan is never served as current.
PLAN_SCHEMA = "margin.virtual.v2"
COMMENT_HEIGHT = 3.2  # mm cap height of the stroke lettering
COMMENT_LEFT = 48.0  # clear of the score column


def signature(view: ScriptReviewOut, exam: Exam, mode: str | None = None) -> str:
    """Binds the plan to what it was drawn from: the reviewed marks and teacher notes, the
    approved guide revision and the comment mode it used (``mode``, default the exam's current
    one). A changed note or guide revision makes the plan stale."""
    data = view.model_dump_json(exclude={"navigation"})
    used = exam.comment_mode if mode is None else mode
    bound = f"{data}|guide:{exam.approved_guide_revision_id}|comments:{used}"
    return hashlib.sha256(bound.encode()).hexdigest()


def _place_comment(
    surface: Surface, text: str, top: float, end: float
) -> list[list[list[float]]] | None:
    """Blank space only: the whole stroke path, with pen clearance, must miss ink, QR codes,
    boxes and every mark already planned on the page."""
    width = text_width(text, COMMENT_HEIGHT)
    if not drawable(text) or COMMENT_LEFT + width > 200:
        return None
    y = top
    while y + COMMENT_HEIGHT <= min(end, 276):
        for x in (COMMENT_LEFT, COMMENT_LEFT + 20, COMMENT_LEFT + 40):
            if x + width > 200:
                continue
            lines = stored(lettering(text, x, y, COMMENT_HEIGHT))
            if surface.reserve(lines):
                return [[[a, b] for a, b in line] for line in lines]
        y += 1.5
    return None


def build(db: Session, actor: User, s: Script, root: Path) -> Item:
    view = script_review(db, actor, s.id)
    guard(view)
    from app.services.guide import script_is_current

    check(script_is_current(db, db.get_one(Exam, s.exam_id), s), "penGuide")
    check(eligible_student(db.get_one(Exam, s.exam_id), s.student), "penChanged")
    check(readiness(db, s.exam_id, s.student_id) == ([], False), "penChanged")
    pages = [p for p in view.pages if not p.is_cover]
    by_id = {p.id: p for p in s.pages}
    checksums = {}
    # v10.1 (G-D02-5): a linked continuation face (sheet.continues) follows the issued pages.
    continued: set[int] = set()
    for i, p in enumerate(pages, 1):
        page = by_id[p.id]
        sheet = db.get(AnswerSheet, page.answer_sheet_id) if page.answer_sheet_id else None
        check(
            sheet
            and sheet.active
            and not sheet.spare
            and sheet.layout == "paper"
            and sheet.page_number == i
            and sheet.exam_id == s.exam_id
            and sheet.student_id == s.student_id,
            "penLayout",
        )
        if sheet and sheet.continues:
            continued.add(p.id)
        else:
            check(not continued, "penLayout")  # never an issued page after a continuation
        checksums[p.id] = digest(root / page.image_path)
    ink = script_red_pen(db, s, root)
    check(pages and set(ink.pages) == {p.id for p in pages}, "penLayout")
    check(ink.total == f"{view.totals.final_total}/{view.totals.max_total}")
    questions = {q.id: q for q in view.questions}
    seen: set[int] = set()
    output: list[Item] = []
    omitted = 0
    suppressed: list[Item] = []
    surfaces: dict[int, Surface] = {}
    bands: dict[int, tuple[int, float, float]] = {}  # question -> (page, top, end) in mm
    for index, p in enumerate(pages):
        layout = ink.pages[p.id]
        check(layout.placed, "penLayout")
        for mark in layout.marks:
            check(not mark.pending and 0 <= mark.x <= 1 and 0 <= mark.y <= 1)
            check(mark.kind in ("tick", "cross", "partial", "total", "score", "comment"))
        path = root / by_id[p.id].image_path
        surface = Surface(upright_image(path, p.rotation))
        check(digest(path) == checksums[p.id], "penChanged")
        surfaces[p.id] = surface
        if p.id in continued:
            # Planned for its registration identity only: no ink, never another face's marks.
            check(not layout.marks, "penLayout")
            sheet = db.get_one(AnswerSheet, by_id[p.id].answer_sheet_id)
            output.append(
                {
                    "id": p.id,
                    "rotation": p.rotation,
                    "sha": checksums[p.id],
                    "registration": {
                        "sheet": sheet.id,
                        "page_number": sheet.page_number,
                        "token": hashlib.sha256(sheet.token.encode()).hexdigest()[:16],
                    },
                    "continuation": True,
                    "items": [],
                }
            )
            continue
        anchors = [m for m in layout.marks if m.kind == "score"]
        totals = [m for m in layout.marks if m.kind == "total"]
        check(anchors and len(totals) == int(index == 0), "penLayout")
        items = []
        count = 0
        for j, anchor in enumerate(anchors):
            qid = anchor.question_id
            if qid is None or qid in seen or qid not in questions:
                raise PenHoldError("penCheck")
            q = questions[qid]
            seen.add(qid)
            count += len(q.points)
            end = anchors[j + 1].y * 297 - 6 if j + 1 < len(anchors) else 276
            bands[qid] = (p.id, anchor.y * 297 + 6, end)
            group, skipped = symbols(surface, q, layout.marks, anchor, end, suppressed)
            items.extend(group)
            omitted += skipped
        check(count == sum(m.kind in ("tick", "cross", "partial") for m in layout.marks))
        if totals:
            t = totals[0]
            check(t.text == ink.total)
            items.append(
                score(
                    surface, "", ink.total, t.x * 210 + len(t.text) * 1.5, t.y * 297, 40, total=True
                )
            )
        sheet = db.get_one(AnswerSheet, by_id[p.id].answer_sheet_id)
        output.append(
            {
                "id": p.id,
                "rotation": p.rotation,
                "sha": checksums[p.id],
                # v9: the registration identity this plan was drawn for. A re-paired page
                # or a replaced sheet makes the plan stale.
                "registration": {
                    "sheet": sheet.id,
                    "page_number": sheet.page_number,
                    "token": hashlib.sha256(sheet.token.encode()).hexdigest()[:16],
                },
                "items": items,
            }
        )
    check(seen == set(questions))
    check(
        sum(m["kind"] == "tick" for page in output for m in page["items"])
        == view.totals.final_total
    )
    exam = db.get_one(Exam, s.exam_id)
    comments = feedback_comments.plan(
        view.questions,
        exam.comment_mode,
        actor.preferred_language.value,
        {qid: band[0] for qid, band in bands.items()},
    )
    by_page = {entry["id"]: entry for entry in output}
    placed: list[Item] = []
    for comment in comments.comments:
        page_id, top, end = bands[comment.question_id]
        lines = _place_comment(surfaces[page_id], comment.text, top, end)
        if lines is None:
            comments.slip.append(comment)  # one copy, on the feedback slip only
            continue
        by_page[page_id]["items"].append(
            {
                "kind": "comment",
                "label": comment.label,
                "source": comment.kind,
                "text": comment.text,
                "lines": lines,
            }
        )
        placed.append({"question": comment.question_id, "page": page_id, "source": comment.kind})
    order = {q.id: i for i, q in enumerate(view.questions)}
    return {
        "schema": PLAN_SCHEMA,
        "positioning": pen_position.POSITION_VERSION,
        "units": "mm",
        "origin": "top-left",
        "paper": [210, 297],
        "pages": output,
        "frame": "upright page, mm from top left, x right, y down",
        "total": ink.total,
        "omitted": omitted,
        "suppressed": suppressed,
        "placement": placement_report(output, suppressed),
        "comments": {
            "mode": comments.mode,
            "font": FONT_VERSION,
            "placed": placed,
            "slip": [
                {"question": c.question_id, "label": c.label, "source": c.kind, "text": c.text}
                for c in sorted(comments.slip, key=lambda c: order[c.question_id])
            ],
            "suppressed": comments.suppressed,
        },
        "revision": signature(view, exam, comments.mode),
        # v10.1: a plan made from simulated model replies says so (labelled in EN and FR).
        "simulated": view.simulated,
    }


def operator(db: Session, exam: Exam) -> User | None:
    policy = exam.stack_policy or {}
    if policy.get("mode") != "f100c1" or exam.released_at:
        return None
    if not isinstance(policy.get("by"), int):
        return None
    user = db.get(User, policy["by"])
    if user and user.is_active and db.scalar(visible_exams(user).where(Exam.id == exam.id)):
        return user
    return None


def tick(factory: sessionmaker[Session], settings: Settings) -> bool:
    """Compute off the main loop. Publish all pages atomically after rechecking authority."""
    if settings.ai_backend != "ollama":
        return False
    with factory() as db:
        exams = list(
            db.scalars(select(Exam).where(Exam.stack_policy["mode"].as_string() == "f100c1"))
        )
        for exam in exams:
            actor = operator(db, exam)
            if not actor:
                continue
            s = db.scalar(
                select(Script)
                .outerjoin(
                    PenRun,
                    and_(
                        PenRun.script_id == Script.id,
                        PenRun.confirmed_at == Script.confirmed_at,
                        or_(
                            PenRun.reason != "",
                            and_(
                                PenRun.plan["positioning"].as_integer()
                                == pen_position.POSITION_VERSION,
                                PenRun.plan["schema"].as_string() == PLAN_SCHEMA,
                            ),
                        ),
                    ),
                )
                .where(
                    Script.exam_id == exam.id,
                    Script.status == ScriptStatus.CONFIRMED,
                    Script.confirmed_at.is_not(None),
                    PenRun.script_id.is_(None),
                )
                .order_by(Script.confirmed_at, Script.id)
                .limit(1)
            )
            if s is None:
                continue
            sid, stamp, policy = s.id, s.confirmed_at, exam.stack_policy
            plan: Item = {}
            reason = ""
            try:
                plan = build(db, actor, s, settings.data_dir)
            except PenHoldError as e:
                reason = str(e)
            except Exception:
                logging.getLogger(__name__).exception("Virtual pen held script %s", sid)
                reason = "penFailed"
            break
        else:
            return False
    with factory() as db:
        current = db.get(Script, sid)
        if not current or current.status != ScriptStatus.CONFIRMED or current.confirmed_at != stamp:
            return False
        exam = db.get_one(Exam, current.exam_id)
        user = operator(db, exam)
        if not user or exam.stack_policy != policy:
            return False
        old = db.get(PenRun, sid)
        if (
            old
            and old.confirmed_at == stamp
            and (
                old.reason
                or (
                    old.plan.get("positioning") == pen_position.POSITION_VERSION
                    and old.plan.get("schema") == PLAN_SCHEMA
                )
            )
        ):
            return False
        if plan:
            try:
                fresh = (
                    signature(script_review(db, user, sid), exam, plan["comments"]["mode"])
                    == plan["revision"]
                )
                paths = {p.id: settings.data_dir / p.image_path for p in current.pages}
                if (
                    not fresh
                    or not all(digest(paths[p["id"]]) == p["sha"] for p in plan["pages"])
                    or not current_sheets(db, current, plan)
                ):
                    reason, plan = "penChanged", {}
            except (OSError, KeyError):
                reason, plan = "penFailed", {}
        db.merge(PenRun(script_id=sid, confirmed_at=stamp, reason=reason, plan=plan))
        audit.record(
            db,
            actor=None,
            entity_type="script",
            entity_id=sid,
            action="virtual_pen",
            new_value={"status": reason or "done"},
        )
        db.commit()
        return True


def current_sheets(db: Session, s: Script, plan: Item) -> bool:
    """Every planned page is still paired with the same active sheet and token."""
    by_id = {p.id: p for p in s.pages}
    for entry in plan["pages"]:
        reg = entry.get("registration")
        page = by_id.get(entry["id"])
        if reg is None or page is None or page.answer_sheet_id != reg["sheet"]:
            return False
        sheet = db.get(AnswerSheet, reg["sheet"])
        if (
            sheet is None
            or not sheet.active
            or hashlib.sha256(sheet.token.encode()).hexdigest()[:16] != reg["token"]
        ):
            return False
    return True


def read(db: Session, user: User, sid: int, root: Path) -> Item:
    s = get_visible_script(db, user, sid)
    run = db.get(PenRun, sid)
    actor = operator(db, db.get_one(Exam, s.exam_id))
    if (
        run
        and not run.reason
        and run.plan.get("positioning") == pen_position.POSITION_VERSION
        and run.plan.get("schema") == PLAN_SCHEMA
        and actor
        and s.status == ScriptStatus.CONFIRMED
        and run.confirmed_at == s.confirmed_at
        and run.plan["revision"]
        == signature(
            script_review(db, actor, sid),
            db.get_one(Exam, s.exam_id),
            run.plan.get("comments", {}).get("mode"),
        )
    ):
        paths = {p.id: root / p.image_path for p in s.pages}
        try:
            if all(
                digest(paths[p["id"]]) == p["sha"] for p in run.plan["pages"]
            ) and current_sheets(db, s, run.plan):
                return run.plan
        except (OSError, KeyError):
            pass
    raise ConflictError("No current virtual plan", code="script.not_confirmed")
