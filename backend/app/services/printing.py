"""Confirmed-only printing, with an explicit uncertain state across hardware failures."""

import io
from datetime import timedelta
from pathlib import Path
from xml.sax.saxutils import escape

from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.pdfgen.canvas import Canvas
from reportlab.platypus import Frame, Paragraph, Spacer, Table
from sqlalchemy import or_, select, update
from sqlalchemy.orm import Session, sessionmaker

from app.clock import utcnow
from app.config import Settings
from app.db.models import Exam, PrintJob, Script, ScriptStatus, User
from app.errors import ConflictError, NotFoundError
from app.exports import fonts
from app.exports.marked_pdf import write_marked_pdf
from app.services import audit, coaching, credentials, ipp
from app.services.access import get_visible_exam, visible_exams
from app.services.decisions import current_decisions
from app.services.exports import _add_red_pen, require_confirmed
from app.services.results import ScriptResult, script_results
from app.services.scan_inbox import hardware


def visible_jobs(db: Session, actor: User) -> list[PrintJob]:
    query = select(PrintJob).where(PrintJob.school_id == actor.school_id)
    if not actor.is_admin:
        query = query.where(
            or_(
                PrintJob.exam_id.in_(visible_exams(actor).with_only_columns(Exam.id)),
                PrintJob.requested_by_id == actor.id,
            )
        )
    return list(db.scalars(query.order_by(PrintJob.id.desc()).limit(100)))


def request_print(
    db: Session,
    actor: User,
    exam_id: int | None,
    script_ids: list[int] | None,
    key: str,
    kind: str,
    unprinted: bool = False,
) -> PrintJob:
    config = hardware(db, actor.school_id)
    if not config.printer_uri:
        raise ConflictError("Configure a printer first", code="hardware.no_printer")
    existing = db.scalar(select(PrintJob).where(PrintJob.request_key == f"{actor.id}:{key}"))
    if existing:
        if (
            existing.school_id != actor.school_id
            or existing.requested_by_id != actor.id
            or existing.exam_id != exam_id
            or existing.kind != kind
        ):
            raise ConflictError("Print request mismatch", code="hardware.print_failed")
        if exam_id is not None:
            get_visible_exam(db, actor, exam_id)
        return existing
    scripts: list[Script] = []
    if exam_id is not None:
        if kind == "test":
            raise ConflictError(
                "Test pages cannot represent student scripts", code="hardware.print_failed"
            )
        exam = get_visible_exam(db, actor, exam_id)
        scripts = list(
            db.scalars(
                select(Script).where(
                    Script.exam_id == exam.id,
                    Script.status == ScriptStatus.CONFIRMED,
                    Script.confirmed_at.is_not(None),
                )
            )
        )
        from app.services.guide import require_current

        # No ink for a script whose marks predate the approved guide (V10-G4).
        for script in scripts if script_ids is None else [s for s in scripts if s.id in script_ids]:
            require_current(db, exam, script)
        if script_ids is not None:
            scripts = [s for s in scripts if s.id in script_ids]
            if len(scripts) != len(set(script_ids)):
                raise ConflictError(
                    "Only confirmed scripts can be printed", code="export.not_confirmed"
                )
        if unprinted and scripts:
            # A feedback slip and a full reprint are different deliverables. Never silently
            # retry a possibly printed copy after losing contact with the printer.
            versions = {s.id: s.confirmed_at.isoformat() for s in scripts if s.confirmed_at}
            printed: set[int] = set()
            in_flight: set[int] = set()
            uncertain: set[int] = set()
            for job in db.scalars(
                select(PrintJob).where(
                    PrintJob.exam_id == exam.id,
                    PrintJob.kind == kind,
                    PrintJob.status.in_(("printed", "queued", "submitting", "sent", "unknown")),
                )
            ):
                matches = {
                    i
                    for i in job.script_ids
                    if i in versions and job.confirmation_versions.get(str(i)) == versions[i]
                }
                if job.status == "printed":
                    printed.update(matches)
                elif job.status == "unknown":
                    uncertain.update(matches)
                else:
                    in_flight.update(matches)
            if uncertain - printed:
                raise ConflictError(
                    "Check the printer before retrying", code="hardware.print_uncertain"
                )
            scripts = [s for s in scripts if s.id not in printed and s.id not in in_flight]
            if not scripts:
                raise ConflictError("No new copies to print", code="hardware.no_new_copies")
        if not scripts:
            raise ConflictError("No confirmed scripts to print", code="export.nothing_confirmed")
        from app.services.provenance import simulated_scripts

        # v10.1: simulated model replies never become a real return.
        if simulated_scripts(db, [s.id for s in scripts]):
            raise ConflictError(
                "Simulated results are never printed as a return", code="print.simulated"
            )
        # Stable insertion order is the initial register order; roster imports preserve it.
        from app.services.roster import exam_students

        positions = {s.id: i for i, s in enumerate(exam_students(db, exam))}
        scripts.sort(key=lambda s: (positions.get(s.student_id, len(positions)), s.student_id))
    elif not actor.is_admin or kind != "test":
        raise NotFoundError("Exam")
    row = PrintJob(
        school_id=actor.school_id,
        requested_by_id=actor.id,
        exam_id=exam_id,
        request_key=f"{actor.id}:{key}",
        script_ids=[s.id for s in scripts],
        confirmation_versions={
            str(s.id): s.confirmed_at.isoformat() for s in scripts if s.confirmed_at
        },
        kind=kind,
        language=actor.preferred_language.value,
        printer_uri=config.printer_uri,
        duplex=config.duplex if kind != "feedback" else False,
    )
    db.add(row)
    db.flush()
    audit.record(
        db,
        actor=actor,
        entity_type="print_job",
        entity_id=row.id,
        action="request",
        new_value={"scripts": row.script_ids, "kind": kind},
    )
    return row


def feedback_pdf(db: Session, results: list[ScriptResult], title: str, language: str) -> bytes:
    """A printable score and action sheet. No generated judgment or private scheme text."""
    fonts.register()
    buffer = io.BytesIO()
    canvas = Canvas(buffer, pagesize=A4)
    canvas.setTitle(title)
    canvas.setAuthor("Margin")
    french = language == "fr"
    width, height = A4
    content_width = width - 80
    text = ParagraphStyle(
        "feedback", fontName=fonts.REGULAR, fontSize=10, leading=15, textColor="#302938"
    )
    small = ParagraphStyle("small", parent=text, fontSize=9, leading=13, textColor="#45574D")
    strong = ParagraphStyle("strong", parent=text, fontName=fonts.BOLD, fontSize=11, leading=16)
    title_style = ParagraphStyle("title", parent=strong, fontSize=16, leading=20)
    decisions = current_decisions(db, [r.script.id for r in results])
    hints = {
        "conceptual_error": "Reprenez la notion et justifiez chaque étape."
        if french
        else "Revisit the idea and explain each step in your own words.",
        "language_expression": "Reformulez la réponse avec les termes précis du cours."
        if french
        else "Rewrite the answer using the key terms from your lesson.",
        "transcription_uncertain": "Comparez le texte lu à votre copie avec le professeur."
        if french
        else "Ask your teacher to check the transcription against your original.",
        "omitted": "Relisez la consigne et complétez la partie manquante."
        if french
        else "Read the prompt again and complete the missing part.",
    }
    for result in results:
        script = result.script
        teacher = db.get(User, script.confirmed_by_id) if script.confirmed_by_id else None
        footer = (
            "Corrigé avec l'aide de Margin IA, vérifié et confirmé par "
            if french
            else "Marked with Margin AI assistance, reviewed and confirmed by "
        ) + (teacher.display_name if teacher else "—")
        if script.automatic:
            footer = (
                "Correction automatique selon le barème approuvé. Aucun contrôle individuel."
                if french
                else "Automatically marked under the approved scheme. No individual teacher review."
            )
        total = result.total_half
        score = "-" if total is None else f"{total / 2:g} / {result.max_half / 2:g}"
        pct = ""
        if total is not None and result.max_half:
            pct = f"{100 * total / result.max_half:.1f}".removesuffix(".0") + "%"
        student = script.student.display_name or ""
        items = [
            Paragraph(escape(title), title_style),
            *([Paragraph(escape(student), text)] if student else []),
            Spacer(1, 16),
        ]
        exam = db.get(Exam, script.exam_id)
        reveal = bool(exam and exam.show_scheme_to_students)
        full: list[str] = []
        revisit: list[str] = []
        for q in result.questions:
            if q.final_half is not None:
                (full if q.final_half == q.question.max_half_marks else revisit).append(
                    q.question.label
                )
        if full:
            label = "Points forts" if french else "Full marks"
            items.append(Paragraph(escape(label + "   ·   " + ", ".join(full)), small))
        if revisit:
            label = "À revoir" if french else "Review next"
            items.append(Paragraph(escape(label + "   ·   " + ", ".join(revisit)), strong))
        items.append(Spacer(1, 16))
        for question in result.questions:
            final = question.final_half
            earned = "-" if final is None else f"{final / 2:g}"
            value = f"{earned} / {question.question.max_half_marks / 2:g}"
            row = Table(
                [[Paragraph(escape(question.question.label), strong), Paragraph(value, strong)]],
                colWidths=[content_width - 100, 100],
                style=[
                    ("BACKGROUND", (0, 0), (-1, -1), "#F2F5F3"),
                    (
                        "BACKGROUND",
                        (1, 0),
                        (1, 0),
                        "#E2EEDB" if final == question.question.max_half_marks else "#FAE9DC",
                    ),
                    ("LEFTPADDING", (0, 0), (-1, -1), 10),
                    ("TOPPADDING", (0, 0), (-1, -1), 6),
                    ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
                ],
            )
            items.append(row)
            if question.comment:
                items.append(Paragraph(escape(question.comment), text))
            seen: set[str] = set()
            guidance = coaching.advice(
                question.question,
                final,
                [
                    (p.final_category, p.description)
                    for p in question.points
                    if p.final_half is not None and p.final_half < p.max_half
                ],
                language,
                reveal,
            )
            if guidance and not question.comment:
                items.append(Paragraph(escape(guidance), text))
                seen.add(guidance)
            for point in question.points:
                if (
                    final is None
                    or final >= question.question.max_half_marks
                    or point.final_half is None
                    or point.final_half >= point.max_half
                ):
                    continue
                decision = decisions.get((script.id, point.point_id))
                hint = hints.get(point.final_category.value if point.final_category else "")
                if hint and hint not in seen and not question.comment and not guidance:
                    items.append(Paragraph(escape(hint), text))
                    seen.add(hint)
                if decision and decision.evidence_refs:
                    if (
                        guidance
                        and not question.comment
                        and decision.evidence
                        and decision.proposed_half_marks == point.final_half
                        and decision.error_category == point.final_category
                    ):
                        sample = " ".join(decision.evidence.split())
                        if len(sample) > 100:
                            sample = sample[:97] + "…"
                        excerpt = ("Relisez" if french else "Recheck") + " “" + sample + "”"
                        if excerpt not in seen:
                            items.append(Paragraph(escape(excerpt), small))
                            seen.add(excerpt)
                    locations = ", ".join(
                        f"page {p}, {'ligne' if french else 'line'} {line + 1}"
                        for page_id, line in decision.evidence_refs
                        for p in [
                            next((pg.position for pg in script.pages if pg.id == page_id), None)
                        ]
                        if p is not None
                    )
                    if locations and locations not in seen:
                        items.append(
                            Paragraph(escape(question.question.label + " · " + locations), small)
                        )
                        seen.add(locations)
            if (
                not seen
                and not question.comment
                and final is not None
                and final < question.question.max_half_marks
            ):
                items.append(
                    Paragraph(
                        "Reprenez cette question avec votre professeur."
                        if french
                        else "Review this question with your teacher.",
                        small,
                    )
                )
            items.append(Spacer(1, 6))
        page = 0
        while items:
            page += 1
            canvas.setFillColorRGB(0.19, 0.15, 0.22)
            canvas.roundRect(40, height - 101, content_width, 63, 6, stroke=0, fill=1)
            canvas.setFillColorRGB(1, 1, 1)
            fonts.draw(
                canvas,
                54,
                height - 63,
                "MARGIN     /     " + ("BILAN" if french else "FEEDBACK"),
                fonts.BOLD,
                12,
            )
            fonts.draw(
                canvas,
                54,
                height - 85,
                f"{script.student.code}     ·     {page}",
                fonts.REGULAR,
                10,
            )
            canvas.setFont(fonts.BOLD, 17)
            canvas.drawRightString(width - 55, height - 75, score + "     " + pct)
            if result.test_model or result.simulated:
                canvas.setFillColorRGB(0.75, 0.10, 0.10)
                fonts.draw(
                    canvas,
                    40,
                    height - 117,
                    "MODÈLE DE TEST / TEST MODEL" if result.test_model else "SIMULÉ / SIMULATED",
                    fonts.BOLD,
                    9,
                )
            frame = Frame(
                40,
                84,
                content_width,
                height - 210,
                leftPadding=0,
                rightPadding=0,
                topPadding=0,
                bottomPadding=0,
            )
            before = items[0]
            frame.addFromList(items, canvas)
            if items and items[0] is before:
                raise ValueError("Feedback block exceeds page height")
            canvas.setStrokeColorRGB(0.78, 0.82, 0.79)
            canvas.line(40, 74, width - 40, 74)
            note = Paragraph(escape(footer), small)
            _, note_height = note.wrapOn(canvas, content_width, 60)
            note.drawOn(canvas, 40, 66 - note_height)
            canvas.showPage()
    canvas.save()
    return buffer.getvalue()


def build_document(db: Session, job: PrintJob, settings: Settings) -> bytes:
    if job.kind == "test":
        buffer = io.BytesIO()
        canvas = Canvas(buffer, pagesize=A4)
        canvas.drawString(60, 750, "Margin - Printer test / Test imprimante - A4")
        canvas.showPage()
        canvas.save()
        return buffer.getvalue()
    if job.kind == "student_credentials":
        actor = db.get(User, job.requested_by_id)
        if (
            actor is None
            or not actor.is_active
            or actor.school_id != job.school_id
            or not job.file_path
        ):
            raise NotFoundError("Requester")
        credentials.require_current_slips(db, actor, job)
        return (settings.data_dir / job.file_path).read_bytes()
    exam = db.get(Exam, job.exam_id)
    if exam is None:
        raise NotFoundError("Exam")
    scripts = []
    actor = db.get(User, job.requested_by_id)
    if actor is None or not actor.is_active:
        raise ConflictError("Requester no longer active", code="hardware.print_changed")
    get_visible_exam(db, actor, exam.id)
    if job.kind == "answer_sheets" and job.file_path:
        return (settings.data_dir / job.file_path).read_bytes()
    for script_id in job.script_ids:
        script = db.get(Script, script_id)
        if script is None or script.exam_id != exam.id:
            raise NotFoundError("Script")
        require_confirmed(script)
        if (
            not script.confirmed_at
            or script.confirmed_at.isoformat() != job.confirmation_versions.get(str(script.id))
        ):
            raise ConflictError(
                "Marks changed; request a fresh print", code="hardware.print_changed"
            )
        scripts.append(script)
    results = script_results(db, exam, scripts, with_pages=True)
    results.sort(key=lambda r: job.script_ids.index(r.script.id))
    if job.kind == "feedback":
        return feedback_pdf(db, results, exam.title, job.language)
    _add_red_pen(db, results, settings, job.language)
    buffer = io.BytesIO()
    write_marked_pdf(
        buffer, results, exam.title, settings.data_dir, job.language, duplex=job.duplex
    )
    return buffer.getvalue()


def retry(db: Session, actor: User, job_id: int, acknowledge_uncertain: bool) -> PrintJob:
    job = next((j for j in visible_jobs(db, actor) if j.id == job_id), None)
    if job is None:
        raise NotFoundError("Print job")
    if job.status not in ("failed", "unknown") or (
        job.status == "unknown" and not acknowledge_uncertain
    ):
        raise ConflictError("Check the printer before retrying", code="hardware.print_uncertain")
    if not job.printer_uri:
        job.printer_uri = hardware(db, actor.school_id).printer_uri or ""
    job.status, job.error_code, job.printer_job_id = "queued", None, None
    audit.record(
        db,
        actor=actor,
        entity_type="print_job",
        entity_id=job.id,
        action="retry",
        new_value={"checked_printer": acknowledge_uncertain},
    )
    return job


def tick(factory: sessionmaker[Session], settings: Settings) -> None:
    with factory() as db:
        # Submission was committed before the network operation. Never resend it on restart.
        for job in db.scalars(
            select(PrintJob).where(
                PrintJob.status == "submitting",
                PrintJob.updated_at < utcnow() - timedelta(seconds=120),
            )
        ):
            job.status, job.error_code = "unknown", "hardware.print_uncertain"
        for job in db.scalars(select(PrintJob).where(PrintJob.status == "sent")):
            try:
                state = ipp.job_state(job.printer_uri, job.printer_job_id or 0)
                if state == 9:
                    job.status, job.error_code = "printed", None
                    audit.record(
                        db, actor=None, entity_type="print_job", entity_id=job.id, action="printed"
                    )
                elif state in (7, 8):
                    # A cancelled/aborted job may already have printed some pages.
                    job.status, job.error_code = "unknown", "hardware.print_uncertain"
            except ipp.PrinterError as exc:
                job.error_code = str(exc)
        db.commit()
        pending = db.scalar(
            select(PrintJob).where(PrintJob.status == "queued").order_by(PrintJob.id).limit(1)
        )
        if pending is None:
            return
        job = pending
        # Claim before producing hardware side effects.
        claimed = db.scalar(
            update(PrintJob)
            .where(PrintJob.id == job.id, PrintJob.status == "queued")
            .values(status="submitting")
            .returning(PrintJob.id)
        )
        db.commit()
        if claimed is None:
            return
        from app.services.provenance import simulated_scripts

        # Revalidated at output: a job can never carry simulated results to a printer.
        if simulated_scripts(db, job.script_ids):
            job.status, job.error_code = "failed", "print.simulated"
            audit.record(
                db, actor=None, entity_type="print_job", entity_id=job.id, action="print_simulated"
            )
            db.commit()
            return
        try:
            document = build_document(db, job, settings)
            ipp.capabilities(job.printer_uri)
        except Exception as exc:
            job.status, job.error_code = (
                "failed",
                getattr(
                    exc,
                    "code",
                    str(exc) if isinstance(exc, ipp.PrinterError) else "hardware.print_failed",
                ),
            )
            db.commit()
            return
        # Do not duplicate private sign-in slips in the general print archive.
        if job.kind != "student_credentials":
            relative = Path("prints") / f"{job.id}.pdf"
            path = settings.data_dir / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(document)
            job.file_path = relative.as_posix()
        if job.kind == "feedback":
            job.duplex = False  # Also protect jobs queued by an earlier application version.
        db.commit()
        try:
            job.printer_job_id = ipp.submit(
                job.printer_uri, document, f"Margin-{job.id}", job.duplex
            )
            job.status, job.error_code = "sent", None
        except ipp.PrinterError:
            job.status, job.error_code = "unknown", "hardware.print_uncertain"
        audit.record(db, actor=None, entity_type="print_job", entity_id=job.id, action=job.status)
        db.commit()
