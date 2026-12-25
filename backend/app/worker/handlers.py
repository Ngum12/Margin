"""Job handlers. Each is idempotent: running it again after a crash skips work already stored.

Errors:
- ModelUnavailableError (server down, timeout, model not pulled) propagates: the job is retried
  with backoff.
- budget.CloudHoldError (amount used up, paused, not authorised) propagates: the job waits
  without using an attempt. Finished questions stay stored; nothing becomes a zero.
- ModelOutputInvalidError after the allowed retries: the script is flagged for manual marking
  with a reason and the job completes. Nothing is invented and nothing partial is stored for
  the failed item.
"""

import logging
import time
from collections.abc import Callable
from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait
from typing import Any

from sqlalchemy import or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from app.ai.factory import build_marker, build_reader
from app.ai.openai_client import OpenAIClient
from app.ai.types import (
    ExamSpec,
    MarkingProposal,
    ModelCallTimeoutError,
    ModelInfo,
    ModelOutputInvalidError,
    ModelUnavailableError,
    PageImage,
    PageText,
    Reader,
)
from app.ai.types import Transcription as AiTranscription
from app.ai.validation import ORIENTATION_TURN
from app.clock import utcnow
from app.config import Settings
from app.db.models import (
    Exam,
    Export,
    ExportStatus,
    JobType,
    MarkDecision,
    ModelCall,
    ModelRole,
    ModelVersion,
    Page,
    PageState,
    School,
    Script,
    ScriptStatus,
    Transcription,
    TranscriptionSource,
)
from app.marks import to_half_marks
from app.services import (
    audit,
    budget,
    continuation,
    exports,
    guide,
    jobs,
    paid_replies,
    stacks,
    transcripts,
    uploads,
    vision,
)
from app.services.ai_marking import exam_spec, mark_key, update_exam_progress
from app.services.answer_sheets import require_complete
from app.services.candidates import identify as identify_candidate
from app.services.identification import identify_spare
from app.services.roster import extract as extract_roster
from app.services.scheme_documents import extract as extract_scheme
from app.subjects.registry import SubjectConfig, get_registry

logger = logging.getLogger(__name__)


class MissingTranscriptionError(Exception):
    """Marking was asked for before every page had a transcription (retried)."""


def _register_model(db: Session, model: ModelInfo, role: ModelRole) -> None:
    exists = db.scalar(
        select(ModelVersion.id).where(
            ModelVersion.name == model.name,
            ModelVersion.version == model.version,
            ModelVersion.role == role,
        )
    )
    if exists is None:
        db.add(ModelVersion(name=model.name, version=model.version, role=role, source=model.source))


def _curriculum(db: Session, exam: Exam) -> str:
    school = db.get(School, exam.school_class.school_id)
    return school.curriculum if school else ""


def _answer_pages(db: Session, script: Script) -> list[Page]:
    return list(
        db.scalars(
            select(Page)
            .where(
                Page.script_id == script.id,
                Page.state == PageState.ASSIGNED,
                Page.is_cover.is_(False),
            )
            .order_by(Page.position)
        )
    )


def _flag_manual(db: Session, script: Script, reason: str) -> None:
    script.manual_reason = reason
    audit.record(
        db,
        actor=None,
        entity_type="script",
        entity_id=script.id,
        action="flag_manual",
        new_value={"reason": reason},
    )
    logger.warning("Script %s flagged for manual marking: %s", script.id, reason)


def process_upload(
    factory: sessionmaker[Session], settings: Settings, payload: dict[str, int]
) -> None:
    uploads.process_upload(factory, settings, payload["upload_id"])


def transcribe_script(
    factory: sessionmaker[Session], settings: Settings, payload: dict[str, int]
) -> None:
    with factory() as db:
        script = db.get(Script, payload["script_id"])
        if script is None or script.manual_reason or script.status != ScriptStatus.WAITING:
            return
        exam = db.get(Exam, script.exam_id)
        if exam is None:  # pragma: no cover
            return
        require_complete(db, exam.id, script.student_id, marking=True)
        subject = get_registry().get(_curriculum(db, exam), exam.subject_code)
        if subject is None:  # pragma: no cover
            return
        if vision.direct_named(settings, exam):
            # The marker independently validates the two printed codes on every crop.
            # No synthetic text or transcription rows are created.
            script.ai_started_at = script.ai_started_at or utcnow()
            if not _answer_pages(db, script):
                _flag_manual(db, script, "ai.no_answer_pages")
                db.commit()
                update_exam_progress(db, script.exam_id)
                db.commit()
                return
            _queue_marker(db, script, settings)
            return
        reader = build_reader(settings)
        _register_model(db, reader.model, ModelRole.READER)
        script.ai_started_at = script.ai_started_at or utcnow()
        db.commit()
        pages = _answer_pages(db, script)
        if not pages:
            _flag_manual(db, script, "ai.no_answer_pages")
            db.commit()
            update_exam_progress(db, script.exam_id)
            db.commit()
            return

        for number, page in enumerate(pages, start=1):
            done = db.scalar(
                select(Transcription.id).where(
                    Transcription.page_id == page.id,
                    Transcription.source == TranscriptionSource.MODEL,
                    Transcription.model_name == reader.model.name,
                    Transcription.model_version == reader.model.version,
                    Transcription.prompt_version == reader.prompt_version,
                )
            )
            if done is not None:
                continue  # resumed after a restart
            _set_step(db, script, "reading", number, len(pages), page.id)
            started = time.monotonic()
            try:
                result = _read_page(db, reader, settings, page, subject)
            except ModelOutputInvalidError as exc:
                _set_step(db, script, None)
                # Literal reasons: tests check every one is translated.
                if isinstance(exc, ModelCallTimeoutError):
                    _flag_manual(db, script, "ai.reader_timeout")
                else:
                    _flag_manual(db, script, "ai.reader_invalid_output")
                db.commit()
                update_exam_progress(db, script.exam_id)
                db.commit()
                return
            db.add(
                Transcription(
                    script_id=script.id,
                    page_id=page.id,
                    text=result.pages[0].text,
                    source=TranscriptionSource.MODEL,
                    model_name=result.model.name,
                    model_version=result.model.version,
                    prompt_version=result.prompt_version,
                    created_at=result.created_at,
                    rotation=page.effective_rotation,
                )
            )
            _record_call(db, ModelRole.READER, reader.model.name, time.monotonic() - started)
            try:
                db.commit()  # each page is kept as soon as it is done
            except IntegrityError:  # pragma: no cover - another worker stored it first
                db.rollback()

        _queue_marker(db, script, settings)


def _queue_marker(db: Session, script: Script, settings: Settings) -> None:
    _set_step(db, script, None)
    script.status = ScriptStatus.TRANSCRIBED
    exam = db.get(Exam, script.exam_id)
    if exam is None or guide.usable_revision_id(db, exam) is None:
        # Intake continues; grading waits for a teacher-approved guide (V10-G4). Approving
        # the guide or starting marking queues the marker.
        db.commit()
        return
    jobs.enqueue(
        db,
        JobType.MARK_SCRIPT,
        {"script_id": script.id},
        mark_key(script.id),
        max_attempts=settings.job_max_attempts,
        requeue=True,
    )
    db.commit()


def _read_page(
    db: Session, reader: Reader, settings: Settings, page: Page, subject: SubjectConfig
) -> AiTranscription:
    """Read one answer page; if the Reader judges it not upright with enough confidence, turn it
    and read it once more, keeping the second read (orientation layer c, owner change 1)."""
    from app.services.answer_sheets import grading_image

    image = settings.data_dir / page.image_path
    sidecar = image.with_suffix(".txt")

    def read() -> AiTranscription:
        masked, rotation = grading_image(db, page, settings)
        return reader.transcribe(
            [
                PageImage(
                    page.id,
                    masked,
                    sidecar if sidecar.is_file() else None,
                    rotation=rotation,
                )
            ],
            subject,
        )

    result = read()
    if settings.orientation_check != "reader" or page.rotation_teacher is not None:
        return result
    judged = result.pages[0]
    turn = ORIENTATION_TURN.get(judged.orientation or "", 0)
    confidence = judged.orientation_confidence or 0.0
    if turn == 0 or confidence < settings.orientation_min_confidence:
        return result
    old = page.effective_rotation
    page.rotation_auto = (page.rotation_auto + turn) % 360
    page.auto_rotation_confidence = confidence
    page.auto_rotation_model = result.model.name
    page.auto_rotation_prompt_version = result.prompt_version
    audit.record(
        db,
        actor=None,
        entity_type="page",
        entity_id=page.id,
        action="auto_rotate",
        old_value={"rotation": old},
        new_value={
            "rotation": page.effective_rotation,
            "orientation": judged.orientation,
            "confidence": confidence,
        },
    )
    logger.info(
        "Page %s judged %s (%.2f); read again turned", page.id, judged.orientation, confidence
    )
    # The second read's own judgement is kept in the logs only: never a further rotation.
    return read()


def _set_step(
    db: Session,
    script: Script,
    step: str | None,
    index: int | None = None,
    total: int | None = None,
    page_id: int | None = None,
) -> None:
    """Record what the worker is doing now, for the live progress view. Committed at once and
    kept apart from the results (no AI output is pending when this is called)."""
    script.ai_step = step
    script.ai_step_index = index
    script.ai_step_total = total
    script.ai_step_page_id = page_id
    script.ai_step_started_at = utcnow() if step else None
    db.commit()


def _record_call(db: Session, role: ModelRole, model: str, seconds: float) -> None:
    db.add(ModelCall(role=role, model_name=model, seconds=round(seconds, 2)))


class _QuestionTimer:
    """Marks each question's start in the progress view and times the previous question."""

    def __init__(self, db: Session, script: Script, model: str) -> None:
        self._db, self._script, self._model = db, script, model
        self._started: float | None = None

    def _close_previous(self) -> None:
        if self._started is not None:
            _record_call(self._db, ModelRole.MARKER, self._model, time.monotonic() - self._started)

    def next_question(self, number: int, total: int) -> None:
        self._close_previous()
        self._started = time.monotonic()
        _set_step(self._db, self._script, "marking", number, total)

    def finish(self) -> None:
        self._close_previous()
        self._started = None
        _set_step(self._db, self._script, None)


def _line_refs(texts: list[PageText], numbers: tuple[int, ...]) -> list[list[int]] | None:
    """Map line numbers of the combined answer (pages joined by a blank line, as
    Transcription.full_text) to [page id, line index within that page]."""
    if not numbers:
        return None
    where: list[tuple[int, int] | None] = []
    for index, page in enumerate(texts):
        if index:
            where.append(None)  # the blank line between pages
        where.extend((page.page_id, n) for n in range(len(page.text.split("\n"))))
    refs: list[list[int]] = []
    for n in numbers:
        ref = where[n - 1] if 0 < n <= len(where) else None
        if ref is not None:
            refs.append([ref[0], ref[1]])
    return refs or None


def _latest_texts(db: Session, pages: list[Page]) -> list[PageText]:
    """Per page, the current transcription (see services.transcripts.current)."""
    texts = []
    for page in pages:
        found = transcripts.current(transcripts.page_versions(db, page.id))
        if found is None:
            raise MissingTranscriptionError(f"page {page.id}")
        texts.append(PageText(page.id, found.text))
    return texts


def transcribe_page(
    factory: sessionmaker[Session], settings: Settings, payload: dict[str, int]
) -> None:
    """A fresh read of one page that a teacher asked for after correcting its orientation. The
    teacher's orientation is final, so the Reader's own judgement is not acted on here."""
    reader = build_reader(settings)
    with factory() as db:
        page = db.get(Page, payload["page_id"])
        if page is None or page.script_id is None:
            return
        script = db.get(Script, page.script_id)
        exam = db.get(Exam, script.exam_id) if script else None
        if script is None or exam is None or script.status == ScriptStatus.CONFIRMED:
            return
        subject = get_registry().get(_curriculum(db, exam), exam.subject_code)
        if subject is None:  # pragma: no cover
            return
        _register_model(db, reader.model, ModelRole.READER)
        rotation = page.effective_rotation
        done = db.scalar(
            select(Transcription.id).where(
                Transcription.page_id == page.id,
                Transcription.source == TranscriptionSource.MODEL,
                Transcription.model_name == reader.model.name,
                Transcription.model_version == reader.model.version,
                Transcription.prompt_version == reader.prompt_version,
                Transcription.rotation == rotation,
            )
        )
        if done is None:
            from app.services.answer_sheets import grading_image

            image, image_rotation = grading_image(db, page, settings)
            try:
                result = reader.transcribe(
                    [PageImage(page.id, image, rotation=image_rotation)], subject
                )
            except ModelOutputInvalidError:
                logger.warning("Fresh read of page %s failed validation", page.id)
                audit.record(
                    db,
                    actor=None,
                    entity_type="page",
                    entity_id=page.id,
                    action="retranscribe_failed",
                )
                db.commit()
                return
            db.add(
                Transcription(
                    script_id=script.id,
                    page_id=page.id,
                    text=result.pages[0].text,
                    source=TranscriptionSource.MODEL,
                    model_name=result.model.name,
                    model_version=result.model.version,
                    prompt_version=result.prompt_version,
                    created_at=result.created_at,
                    rotation=rotation,
                )
            )
        page.rotated_after_transcription = False
        db.commit()


def _cloud_call(
    settings: Settings,
    spec: ExamSpec,
    images: list[bytes],
    figure: bool,
    drawing: bool,
    paired: bool = False,
    continued: int = 0,
    script: tuple[int, int] | None = None,
) -> tuple[MarkingProposal, float]:
    start = time.monotonic()
    client = OpenAIClient(settings)
    label: dict[str, Any] = {}
    if script:
        run_key = f"script:{script[0]}:run:{script[1]}"
        label = {
            "run_key": run_key,
            "script_id": script[0],
            "replies": paid_replies.Replies(settings, script[0], run_key, spec.questions[0].id),
        }
    # v10.1 (G-D02-3): every request of this question is ledgered with its run and purpose.
    with budget.call(question_id=spec.questions[0].id, **label):
        proposal = vision.assess_regions(
            settings,
            spec,
            client.model,
            client,
            images,
            figure,
            drawing=drawing,
            paired=paired,
            continued=continued,
        )
    return proposal, time.monotonic() - start


def _require_same_guide(
    db: Session, exam: Exam, script: Script, revision_id: int, run: int
) -> None:
    """A guide approval or clarification while this job ran makes its run stale. The capped
    job retry starts again under whatever revision is approved then (V10-G4)."""
    db.refresh(exam)
    db.refresh(script)
    if script.ai_run != run or guide.usable_revision_id(db, exam) != revision_id:
        raise ModelUnavailableError("guide_changed")


def _parallel_mark(
    db: Session,
    settings: Settings,
    script: Script,
    exam: Exam,
    spec: ExamSpec,
    previous_version: str | None,
    revision_id: int,
) -> bool:
    """Bound requests and image memory to one window. Only the worker writes checkpoints."""
    current_run = script.ai_run
    done = set(
        db.scalars(
            select(MarkDecision.mark_scheme_point_id).where(
                MarkDecision.script_id == script.id,
                MarkDecision.ai_run == current_run,
                MarkDecision.model_name == settings.openai_model,
                MarkDecision.model_version == previous_version,
                MarkDecision.prompt_version == vision.CLOUD_VERSION,
            )
        )
    )
    original = {q.id: q for q in exam.questions}
    remaining = [q for q in spec.questions if not all(p.id in done for p in q.points)]
    if settings.openai_parallel_questions > 1:
        remaining.sort(
            key=lambda q: (
                not (original[q.id].answer_space == "drawing" or original[q.id].figure_path)
            )
        )
    queue = iter(remaining)
    total = len(spec.questions)
    complete = sum(all(p.id in done for p in q.points) for q in spec.questions)
    failed = False
    outage: ModelUnavailableError | None = None
    pending: set[Future[tuple[MarkingProposal, float]]] = set()
    limit = settings.openai_parallel_questions
    paired_ids = {q.id for q in remaining[: max(0, limit - len(remaining))]}
    with ThreadPoolExecutor(max_workers=limit, thread_name_prefix="margin-marker") as pool:
        while True:
            while not outage and len(pending) < limit:
                item = next(queue, None)
                if item is None:
                    break
                question = original[item.id]
                try:
                    images = vision.regions(db, script, question, settings)
                except (OSError, ValueError, ModelOutputInvalidError):
                    images = []
                if not images:
                    failed = True
                    complete += 1
                    continue
                pending.add(
                    pool.submit(
                        _cloud_call,
                        settings,
                        ExamSpec(spec.subject, (item,)),
                        images,
                        bool(question.figure_path),
                        question.answer_space == "drawing",
                        item.id in paired_ids,
                        len(continuation.linked(db, script).get(question.id, [])),
                        (script.id, current_run),
                    )
                )
            if not pending:
                break
            _set_step(db, script, "marking", complete + 1, total)
            finished, pending = wait(pending, return_when=FIRST_COMPLETED)
            for result in finished:
                complete += 1
                try:
                    proposal, seconds = result.result()
                except ModelUnavailableError as exc:
                    # Drain already-sent calls, then let the job queue back off. A hold wins:
                    # it says what an administrator must do and never uses up an attempt.
                    if not isinstance(outage, budget.CloudHoldError):
                        outage = exc
                    if str(exc) == "openai_version_changed":
                        # Never resume from replies of a model version that is gone.
                        paid_replies.forget(db, script.id)
                        db.commit()
                    continue
                except (ModelOutputInvalidError, OSError):
                    failed = True
                    continue
                if previous_version and proposal.model.version != previous_version:
                    outage = ModelUnavailableError("openai_version_changed")
                    paid_replies.forget(db, script.id)
                    db.commit()
                    continue
                previous_version = proposal.model.version
                db.refresh(script)
                if (
                    script.status != ScriptStatus.TRANSCRIBED
                    or script.ai_run != current_run
                    or script.manual_reason
                ):
                    raise ModelUnavailableError("stale_marking_run")
                _register_model(db, proposal.model, ModelRole.MARKER)
                _record_call(db, ModelRole.MARKER, proposal.model.name, seconds)
                for point in proposal.questions[0].points:
                    if point.point_id in done:
                        continue
                    trusted = point.verification and point.verification["status"] == "verified"
                    db.add(
                        MarkDecision(
                            script_id=script.id,
                            mark_scheme_point_id=point.point_id,
                            proposed_half_marks=to_half_marks(point.awarded_marks)
                            if trusted
                            else None,
                            evidence=point.evidence,
                            confidence=point.confidence,
                            error_category=point.error_category,
                            verification=point.verification,
                            model_name=proposal.model.name,
                            model_version=proposal.model.version,
                            prompt_version=proposal.prompt_version,
                            proposed_at=proposal.created_at,
                            ai_run=current_run,
                            guide_revision_id=revision_id,
                            provenance=budget.provenance(settings, cloud=True),
                        )
                    )
                paid_replies.forget(db, script.id, proposal.questions[0].question_id)
                db.commit()
                _require_same_guide(db, exam, script, revision_id, current_run)
        if outage:
            raise outage
    return failed


def mark_script(
    factory: sessionmaker[Session], settings: Settings, payload: dict[str, int]
) -> None:
    marker = build_marker(settings)
    cloud = marker if isinstance(marker, OpenAIClient) else None
    with factory() as db:
        script = db.get(Script, payload["script_id"])
        if script is None or script.manual_reason or script.status != ScriptStatus.TRANSCRIBED:
            return
        exam = db.get(Exam, script.exam_id)
        if exam is None:
            return
        require_complete(db, exam.id, script.student_id, marking=True)
        revision_id = guide.usable_revision_id(db, exam)
        if revision_id is None:
            logger.info("Marking of script %s waits for an approved guide", script.id)
            return
        if cloud:
            budget.require_open(settings)
        model = marker.model
        if isinstance(marker, OpenAIClient):
            prompt_version = vision.CLOUD_VERSION
        else:
            prompt_version = marker.prompt_version
            _register_model(db, model, ModelRole.MARKER)
        # A replacement must never inherit another model's partial decisions. Retain the
        # old rows for audit, switch runs before writing, and resume same-model checkpoints.
        previous = {
            (name, version)
            for name, version in db.execute(
                select(MarkDecision.model_name, MarkDecision.model_version)
                .where(
                    MarkDecision.script_id == script.id,
                    MarkDecision.ai_run == script.ai_run,
                    # Teacher-only rows carried forward by a guide clarification (V10-G5)
                    # have no model and never decide which model the run belongs to.
                    MarkDecision.model_name.is_not(None),
                )
                .distinct()
            )
        }
        previous_version = next(iter(previous))[1] if len(previous) == 1 else None
        same_cloud = (
            cloud
            and previous_version
            and previous_version.startswith("openai:")
            and previous == {(model.name, previous_version)}
        )
        if previous and not same_cloud and previous != {(model.name, model.version)}:
            script.ai_run += 1
            audit.record(
                db,
                actor=None,
                entity_type="script",
                entity_id=script.id,
                action="marker_changed",
                new_value={"ai_run": script.ai_run, "model": model.name},
            )
            previous_version = None
        if (
            cloud
            and previous_version
            and db.scalar(
                select(MarkDecision.id).where(
                    MarkDecision.script_id == script.id,
                    MarkDecision.ai_run == script.ai_run,
                    MarkDecision.prompt_version != vision.CLOUD_VERSION,
                )
            )
        ):
            script.ai_run += 1
            previous_version = None
            audit.record(
                db,
                actor=None,
                entity_type="script",
                entity_id=script.id,
                action="verification_changed",
                new_value={"ai_run": script.ai_run},
            )
        if db.scalar(
            select(MarkDecision.id).where(
                MarkDecision.script_id == script.id,
                MarkDecision.ai_run == script.ai_run,
                or_(
                    MarkDecision.guide_revision_id.is_(None),
                    MarkDecision.guide_revision_id != revision_id,
                ),
            )
        ):
            # Never finish a run whose earlier checkpoints used another guide revision.
            script.ai_run += 1
            previous_version = None
            audit.record(
                db,
                actor=None,
                entity_type="script",
                entity_id=script.id,
                action="guide_revision_changed",
                new_value={"ai_run": script.ai_run, "guide_revision_id": revision_id},
            )
        db.commit()
        current_run = script.ai_run
        texts = (
            []
            if vision.direct_named(settings, exam)
            else _latest_texts(db, _answer_pages(db, script))
        )
        transcription = AiTranscription(texts, model, prompt_version, utcnow())
        use_vision = settings.ai_backend == "ollama"
        spec = exam_spec(exam, _curriculum(db, exam), visual=use_vision)
        questions = {q.id: q for q in exam.questions}
        if isinstance(marker, OpenAIClient):
            try:
                failures = _parallel_mark(
                    db, settings, script, exam, spec, previous_version, revision_id
                )
            except Exception:
                db.rollback()
                raise
            finally:
                _set_step(db, script, None)
        else:
            timer = _QuestionTimer(db, script, model.name)
            failures = False
            try:
                for number, question in enumerate(spec.questions, start=1):
                    original = questions[question.id]
                    visual = use_vision and vision.needs_image(original)
                    version = vision.VERSION if visual else prompt_version
                    expected = {p.id for p in question.points}
                    done = set(
                        db.scalars(
                            select(MarkDecision.mark_scheme_point_id).where(
                                MarkDecision.script_id == script.id,
                                MarkDecision.mark_scheme_point_id.in_(expected),
                                MarkDecision.model_name == model.name,
                                MarkDecision.model_version == (previous_version or model.version),
                                MarkDecision.prompt_version == version,
                                MarkDecision.ai_run == current_run,
                            )
                        )
                    )
                    if done == expected:
                        continue
                    timer.next_question(number, len(spec.questions))
                    if visual:
                        try:
                            proposal = vision.assess(
                                db,
                                settings,
                                script,
                                original,
                                ExamSpec(spec.subject, (question,)),
                                model,
                            )
                        except (ModelOutputInvalidError, OSError):
                            # No guesses from the transcription for an unseen drawing.
                            # Leave the affected question open and finish the other ones.
                            logger.warning("Visual review required for question %s", question.id)
                            continue
                    else:
                        marker.on_question = None
                        proposal = marker.mark(transcription, ExamSpec(spec.subject, (question,)))
                    for result in proposal.questions:
                        for point in result.points:
                            if point.point_id in done:
                                continue
                            db.add(
                                MarkDecision(
                                    script_id=script.id,
                                    mark_scheme_point_id=point.point_id,
                                    proposed_half_marks=to_half_marks(point.awarded_marks),
                                    evidence=point.evidence,
                                    confidence=point.confidence,
                                    error_category=point.error_category,
                                    model_name=proposal.model.name,
                                    model_version=proposal.model.version,
                                    prompt_version=proposal.prompt_version,
                                    proposed_at=proposal.created_at,
                                    ai_run=current_run,
                                    evidence_refs=_line_refs(texts, point.evidence_lines),
                                    guide_revision_id=revision_id,
                                    # Mock output is a test model, labelled as such.
                                    provenance=None
                                    if settings.ai_backend == "mock"
                                    else budget.provenance(settings, cloud=False),
                                )
                            )
                    failures = failures or bool(proposal.failed_question_ids)
                    db.commit()  # checkpoint every completed question, not the whole script
                    _require_same_guide(db, exam, script, revision_id, current_run)
            finally:
                marker.on_question = None
                timer.finish()
        _require_same_guide(db, exam, script, revision_id, current_run)
        paid_replies.forget(db, script.id)
        if failures:
            _flag_manual(db, script, "ai.marker_invalid_output")
        else:
            script.status = ScriptStatus.AI_MARKED
            try:
                with db.begin_nested():
                    stacks.finish(db, exam, script, settings)
            except Exception:
                logger.exception("Automatic return held for script %s", script.id)
        db.commit()
        update_exam_progress(db, script.exam_id)
        db.commit()


def _run_export(
    factory: sessionmaker[Session],
    payload: dict[str, Any],
    build: Callable[[Session, Export], None],
) -> None:
    """Build one export file. A failure marks the export failed (shown to the teacher) and
    completes the job: retrying would not help a broken file and must not loop."""
    with factory() as db:
        export = db.get(Export, payload["export_id"])
        if export is None or export.status != ExportStatus.PENDING:
            return  # already built (resumed after a restart) or removed
        try:
            build(db, export)
            db.commit()
        except Exception:
            db.rollback()
            logger.exception("Export %s failed", payload["export_id"])
            export = db.get(Export, payload["export_id"])
            if export is not None:
                exports.fail(db, export, "export.failed")
                db.commit()


def export_pdfs(
    factory: sessionmaker[Session], settings: Settings, payload: dict[str, Any]
) -> None:
    _run_export(factory, payload, lambda db, e: exports.build_class_pdf(db, e, settings))


def export_dataset(
    factory: sessionmaker[Session], settings: Settings, payload: dict[str, Any]
) -> None:
    exam_ids = [int(i) for i in payload.get("exam_ids", [])]
    _run_export(factory, payload, lambda db, e: exports.build_dataset(db, e, exam_ids, settings))


HANDLERS = {
    JobType.EXTRACT_ROSTER: extract_roster,
    JobType.EXTRACT_SCHEME: extract_scheme,
    JobType.IDENTIFY_SPARE: identify_spare,
    JobType.IDENTIFY_CANDIDATE: identify_candidate,
    JobType.PROCESS_UPLOAD: process_upload,
    JobType.TRANSCRIBE_SCRIPT: transcribe_script,
    JobType.MARK_SCRIPT: mark_script,
    JobType.TRANSCRIBE_PAGE: transcribe_page,
    JobType.EXPORT_PDFS: export_pdfs,
    JobType.EXPORT_DATASET: export_dataset,
}
