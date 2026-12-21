"""Question papers (D-077): candidate numbers, notation, text import, the printed paper,
recognition of photocopied pages, box reading and typed codes."""

import io
import json
from pathlib import Path
from typing import Any

import segno
import zxingcpp
from fastapi import FastAPI
from PIL import Image, ImageFilter
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.ai.eval_cli import paper_box_preparer
from app.config import Settings
from app.db.models import (
    AnswerSheet,
    IntakePage,
    Page,
    PageState,
    PaperBox,
    Script,
    Student,
    UnassignedReason,
)
from app.papers import notation
from app.pdf.render_worker import _read_qr, render
from app.services import answer_sheets, scan_inbox
from app.services.candidates import identify
from app.services.paper_text import parse
from app.sheets.candidate import (
    CandidateProblem,
    check_digit,
    format_number,
    parse_candidate,
)
from app.sheets.tokens import parse_payload
from tests.conftest import World
from tests.factories import ApiUser, Factory, make_ready_exam, run_jobs, upload_pdf
from tests.fake_ollama import FakeOllama
from tests.scan_builder import ScanBuilder, render_pdf_pages

# --- candidate numbers ------------------------------------------------------------------------


def test_candidate_numbers_carry_a_check_digit_that_catches_misreads() -> None:
    assert format_number(147) == f"0147-{check_digit(147)}"
    assert parse_candidate(format_number(147)).number == 147
    assert parse_candidate(format_number(147).replace("-", " ")).number == 147
    assert parse_candidate(format_number(147).replace("-", "")).number == 147
    for number in range(1, 2000):
        written = format_number(number).replace("-", "")
        for position in range(5):
            for digit in "0123456789":
                if digit == written[position]:
                    continue
                misread = written[:position] + digit + written[position + 1 :]
                # Every single wrong digit is caught (Luhn).
                assert parse_candidate(misread).number is None, misread
    assert parse_candidate("").problem is CandidateProblem.EMPTY
    assert parse_candidate("??").problem is CandidateProblem.EMPTY
    assert parse_candidate("01?7-3").problem is CandidateProblem.MALFORMED
    assert parse_candidate("0000-0").problem is CandidateProblem.BAD_CHECK


def test_every_new_student_gets_the_next_permanent_number(world: World, factory: Factory) -> None:
    first = factory.student(world.class_a, "AAAAAA", "Ada")
    second = factory.student(world.class_b, "BBBBBB", "Ben")
    third = factory.student(world.class_a, "CCCCCC", "Cy")
    assert [first.candidate_number, second.candidate_number, third.candidate_number] == [1, 2, 3]


# --- notation and text import -----------------------------------------------------------------


def test_notation_parses_chemistry_and_mathematics() -> None:
    atoms = notation.parse("H_2O -> Na^+ + SO_4^{2-} <=> \\Delta x^2")
    texts = [(a.text, a.rise > 0, a.rise < 0) for a in atoms if a.kind == "text"]
    assert ("2", False, True) in texts
    assert ("+", True, False) in texts
    assert ("2-", True, False) in texts
    assert any("→" in a.text for a in atoms)
    assert any("⇌" in a.text for a in atoms)
    assert any("Δ" in a.text for a in atoms)
    fraction = notation.parse("{x^2 - 1/x + 1}")
    assert fraction[0].kind == "frac"
    assert notation.parse("sqrt(x+1)")[0].kind == "sqrt"
    assert notation.parse("25 \\degC")[-1].text == "°C"
    assert notation.parse("a\\_b")[0].text == "a_b"
    lines = notation.layout("word " * 80, 11, 200)
    assert len(lines) > 5


def test_pasted_questions_are_split_without_inventing_marks() -> None:
    scheme = parse(
        "Answer all questions.\n"
        "Section A\n"
        "1. The table shows some elements.\n"
        "(a) State the symbol of sodium. [1]\n"
        "(b) Calculate the relative formula mass of H_2O. (2 marks)\n"
        "2 Explain what an isotope is.\n"
        "Partie B\n"
        "Q3 Copper reacts with nitric acid.\n"
        "b) (i) Write the equation. [2]\n"
        "(ii) Name the gas. [1]\n"
        "4 (a) Draw the apparatus. [3]\n"
    )
    found = {q.label: q for q in scheme.questions}
    assert list(found) == ["1(a)", "1(b)", "2", "3(b)(i)", "3(b)(ii)", "4(a)"]
    assert found["1(a)"].prompt_text.startswith("The table shows some elements.")
    assert found["1(a)"].max_marks == 1
    assert found["1(b)"].answer_space == "working"
    assert found["2"].max_marks == 0  # nothing printed: the teacher fills it in
    assert found["3(b)(i)"].section == "Partie B"
    assert found["4(a)"].answer_space == "drawing"


# --- the paper, printed, scanned and recognised -----------------------------------------------


def _paper_scheme() -> dict[str, Any]:
    return {
        "questions": [
            {
                "label": "1(a)",
                "prompt_text": "Balance H_2 + O_2 -> H_2O.",
                "max_marks": 2,
                "answer_space": "lines",
                "answer_lines": 4,
                "points": [{"description": "2H_2 + O_2 -> 2H_2O", "marks": 2}],
            },
            {
                "label": "1(b)",
                "prompt_text": "Calculate {3/4} of 12.",
                "max_marks": 1,
                "answer_space": "working",
                "answer_lines": 6,
                "section": "Section A",
                "points": [{"description": "9", "marks": 1}],
            },
            {
                "label": "2",
                "prompt_text": "Draw the apparatus.",
                "max_marks": 3,
                "answer_space": "drawing",
                "answer_lines": 30,
                "points": [{"description": "Labelled flask", "marks": 3}],
            },
        ]
    }


def _ready_paper_exam(alice: ApiUser, class_id: int, subject: str = "chemistry") -> dict[str, Any]:
    exam = alice.post(
        "/api/exams", json={"class_id": class_id, "subject_code": subject, "title": "Mock"}
    ).json()
    saved = alice.put(f"/api/exams/{exam['id']}/mark-scheme", json=_paper_scheme())
    assert saved.status_code == 200, saved.text
    stored = alice.get(f"/api/exams/{exam['id']}").json()
    assert stored["questions"][1]["answer_space"] == "working"
    assert stored["questions"][2]["answer_lines"] == 30
    ready = alice.put(f"/api/exams/{exam['id']}/status", json={"status": "ready"})
    assert ready.status_code == 200, ready.text
    body: dict[str, Any] = ready.json()
    return body


def _ingest(app: FastAPI, world: World, settings: Settings, path: Path, pdf: bytes) -> None:
    path.write_bytes(pdf)
    with app.state.sessionmaker() as db:
        batch = scan_inbox.receive(db, world.school.id, path, settings)
        assert batch
        batch_id = batch.id
        db.commit()
    scan_inbox.process(app.state.sessionmaker, settings, batch_id)


def test_photocopy_master_pages_find_their_students_by_number_and_name(
    app: FastAPI, world: World, factory: Factory, settings: Settings, tmp_path: Path
) -> None:
    alice = ApiUser(app, "alice")
    ada = factory.student(world.class_a, "AAAAAA", "Ada Lovelace")
    ben = factory.student(world.class_a, "BBBBBB", "Ben Okafor")
    exam = _ready_paper_exam(alice, world.class_a.id)
    exam_id = exam["id"]

    # Preview: real pages, no codes.
    preview = alice.get(f"/api/exams/{exam_id}/paper/preview")
    assert preview.status_code == 200, preview.text
    pages = preview.json()["pages"]
    assert len(pages) >= 2
    assert alice.get(pages[0]).status_code == 200
    pdf_preview = alice.get(f"/api/exams/{exam_id}/paper/preview.pdf").content
    assert all(_read_qr(p)["texts"] == [] for p in render_pdf_pages(pdf_preview))

    assert alice.get(f"/api/exams/{exam_id}/paper.pdf").status_code == 409
    issued = alice.post(f"/api/exams/{exam_id}/paper/issue")
    assert issued.status_code == 200, issued.text
    assert issued.json()["issued_mode"] == "master"
    page_count = issued.json()["pages"]
    master = render_pdf_pages(alice.get(f"/api/exams/{exam_id}/paper.pdf").content)
    assert len(master) == page_count + 1  # the paper and one continuation sheet
    for image in master:
        texts = _read_qr(image)["texts"]
        assert len(texts) == 1  # both corners carry the same code
        assert parse_payload(texts[0]).token
    # Reissuing keeps the codes, so a reprint is identical.
    again = render_pdf_pages(alice.get(f"/api/exams/{exam_id}/paper.pdf").content)
    assert [_read_qr(i)["texts"] for i in again] == [_read_qr(i)["texts"] for i in master]
    with app.state.sessionmaker() as db:
        boxes = list(db.scalars(select(PaperBox).where(PaperBox.exam_id == exam_id)))
        assert {b.kind for b in boxes} == {"lines", "working", "drawing"}
        ada_number = format_number(db.get_one(Student, ada.id).candidate_number)
        ben_number = format_number(db.get_one(Student, ben.id).candidate_number)

    # Ada's page 1 and Ben's page 1 and a page with a wrong check digit arrive.
    _ingest(
        app,
        world,
        settings,
        tmp_path / "pile.pdf",
        ScanBuilder().add(master[0]).add(master[0]).add(master[0].rotate(180)).build(),
    )
    with app.state.sessionmaker() as db:
        items = list(db.scalars(select(IntakePage).order_by(IntakePage.source_index)))
        assert [i.reason for i in items] == ["candidate"] * 3
        item_ids = [i.id for i in items]
    replies = [
        {"candidate_number": ada_number, "name": "ada lovelace"},
        {"candidate_number": ben_number, "name": "Ada Lovelace"},  # number and name disagree
        {"candidate_number": ada_number[:-1] + str((int(ada_number[-1]) + 1) % 10), "name": ""},
    ]
    with FakeOllama() as fake:
        for reply in replies:
            fake.replies.append(json.dumps(reply))
        local = settings.model_copy(update={"ai_backend": "ollama", "model_base_url": fake.url})
        for item_id in item_ids:
            identify(app.state.sessionmaker, local, {"intake_page_id": item_id})
            identify(app.state.sessionmaker, local, {"intake_page_id": item_id})  # idempotent
        assert len(fake.requests) == 3
        # Only the strip with the number and name is sent: never the answers.
        sent = fake.requests[0]["messages"][-1]["images"][0]
        assert sent
    with app.state.sessionmaker() as db:
        placed, mismatch, bad = (db.get_one(IntakePage, i) for i in item_ids)
        assert placed.page_id is not None
        assert placed.identification_note == "matched"
        assert mismatch.page_id is None
        assert mismatch.identification_note == "name_mismatch"
        assert mismatch.suggested_student_id is None
        assert bad.page_id is None
        assert bad.identification_note == "bad_check"
        assert bad.suggested_student_id is None
        page = db.get_one(Page, placed.page_id)
        sheet = db.get_one(AnswerSheet, page.answer_sheet_id)
        assert (sheet.layout, sheet.student_id, sheet.page_number) == ("paper", ada.id, 1)
        missing, _ = answer_sheets.readiness(db, exam_id, ada.id)
        assert missing == list(range(2, page_count + 1))
        # Box reading: only labelled answer boxes go to the model.
        composite, rotation = answer_sheets.grading_image(db, page, settings)
        assert rotation == 0
        assert "boxes" in composite.name
        with Image.open(composite) as image:
            assert image.height < image.width * 1.2  # the answer boxes, not the whole page

    # The teacher places the mismatched page with Ben (the duplicate of Ada's page 1 is refused).
    assert (
        alice.post(
            f"/api/intake/{item_ids[2]}/assign",
            json={"exam_id": exam_id, "student_id": ada.id},
        ).status_code
        == 409
    )
    assert (
        alice.post(
            f"/api/intake/{item_ids[1]}/assign",
            json={"exam_id": exam_id, "student_id": ben.id},
        ).status_code
        == 204
    )
    matching = alice.get(f"/api/exams/{exam_id}/paper/matching").json()
    assert matching == {"matched": 2, "need_you": 1}

    # Typed code fallback.
    payload = _read_qr(master[1])["texts"][0]
    found = alice.get(f"/api/sheet-codes/{payload}")
    assert found.status_code == 200, found.text
    assert found.json()["page_number"] == 2
    assert alice.get("/api/sheet-codes/NOTACODE").status_code == 404


def test_uploaded_photocopies_wait_for_the_number_then_return_to_any_student(
    app: FastAPI, world: World, factory: Factory, settings: Settings
) -> None:
    alice = ApiUser(app, "alice")
    ada = factory.student(world.class_a, "AAAAAA", "Ada Lovelace")
    ben = factory.student(world.class_a, "BBBBBB", "Ben Okafor")
    exam = _ready_paper_exam(alice, world.class_a.id)
    exam_id = exam["id"]
    alice.post(f"/api/exams/{exam_id}/paper/issue")
    master = render_pdf_pages(alice.get(f"/api/exams/{exam_id}/paper.pdf").content)
    upload_pdf(alice, exam_id, ScanBuilder().add(master[0]).add(master[-1]).build())
    with app.state.sessionmaker() as db:
        pages = list(db.scalars(select(Page).order_by(Page.source_page_index)))
        assert [p.unassigned_reason for p in pages] == [UnassignedReason.CANDIDATE_NUMBER] * 2
        page_ids = [p.id for p in pages]
        ada_number = format_number(db.get_one(Student, ada.id).candidate_number)
    with FakeOllama() as fake:
        fake.default_reply = json.dumps({"candidate_number": ada_number, "name": "Ada Lovelace"})
        local = settings.model_copy(update={"ai_backend": "ollama", "model_base_url": fake.url})
        for page_id in page_ids:  # the worker job (a no-op in mock mode during the upload)
            identify(app.state.sessionmaker, local, {"page_id": page_id})
    with app.state.sessionmaker() as db:
        first, continuation = (db.get_one(Page, i) for i in page_ids)
        assert first.state == PageState.ASSIGNED
        assert first.position == 1
        assert continuation.state == PageState.ASSIGNED
        issued_pages = len(master) - 1
        assert continuation.position == issued_pages + 1
        script = db.scalar(select(Script).where(Script.student_id == ada.id))
        assert script
    # Returned to the tray, a photocopied page can go to another student.
    returned = alice.post(f"/api/exams/{exam_id}/pages/unassign", json={"page_ids": [page_ids[0]]})
    assert returned.status_code in (200, 204), returned.text
    moved = alice.post(
        f"/api/exams/{exam_id}/pages/assign",
        json={"page_ids": [page_ids[0]], "student_id": ben.id},
    )
    assert moved.status_code in (200, 204), moved.text
    with app.state.sessionmaker() as db:
        page = db.get_one(Page, page_ids[0])
        sheet = db.get_one(AnswerSheet, page.answer_sheet_id)
        assert sheet.student_id == ben.id


def test_named_papers_print_each_student_and_drawings_stay_with_the_teacher(
    app: FastAPI, world: World, factory: Factory, tmp_path: Path
) -> None:
    alice = ApiUser(app, "alice")
    factory.student(world.class_a, "AAAAAA", "Ada Lovelace")
    factory.student(world.class_a, "BBBBBB", "Ben Okafor")
    exam = _ready_paper_exam(alice, world.class_a.id)
    exam_id = exam["id"]
    settings = alice.get(f"/api/exams/{exam_id}/paper").json()["settings"]
    changed = alice.put(
        f"/api/exams/{exam_id}/paper",
        json={**settings, "mode": "named", "continuation_sheets": 2, "duration_minutes": 60},
    )
    assert changed.status_code == 200, changed.text
    issued = alice.post(f"/api/exams/{exam_id}/paper/issue").json()
    images = render_pdf_pages(alice.get(f"/api/exams/{exam_id}/paper.pdf").content)
    assert len(images) == 2 * issued["pages"] + 2
    codes = {_read_qr(i)["texts"][0] for i in images[: 2 * issued["pages"]]}
    assert len(codes) == 2 * issued["pages"]  # one code per student per page

    # The evaluation command reads pages box by box with the downloaded box file.
    boxes = alice.get(f"/api/exams/{exam_id}/paper/boxes.json")
    assert boxes.status_code == 200
    box_file = tmp_path / "boxes.json"
    box_file.write_text(boxes.text, encoding="utf-8")
    images[0].save(tmp_path / "page1.png")
    prepare = paper_box_preparer(box_file, tmp_path / "work")
    prepared = prepare(tmp_path / "page1.png")
    assert prepared != tmp_path / "page1.png"
    blank = tmp_path / "page1-blank.png"
    Image.new("RGB", (1654, 2339), "white").save(blank)
    assert prepare(blank) == blank  # no codes: the whole page is read
    with app.state.sessionmaker() as db:
        from app.db.models import Exam
        from app.services.ai_marking import exam_spec

        spec = exam_spec(db.get_one(Exam, exam_id), "cm_gce_ol")
        assert [q.label for q in spec.questions] == ["1(a)", "1(b)"]


def test_paper_changes_are_refused_once_pages_were_scanned(
    app: FastAPI, world: World, factory: Factory
) -> None:
    alice = ApiUser(app, "alice")
    factory.student(world.class_a, "AAAAAA", "Ada Lovelace")
    exam = make_ready_exam(alice, world.class_a.id)
    exam_id = exam["id"]
    assert alice.post(f"/api/exams/{exam_id}/paper/issue").status_code == 200
    master = render_pdf_pages(alice.get(f"/api/exams/{exam_id}/paper.pdf").content)
    upload_pdf(alice, exam_id, ScanBuilder().add(master[0]).build())
    settings = alice.get(f"/api/exams/{exam_id}/paper").json()["settings"]
    refused = alice.put(f"/api/exams/{exam_id}/paper", json={**settings, "mode": "named"})
    assert refused.status_code == 409
    assert refused.json()["code"] == "paper.mode_locked"


def test_drawing_boxes_and_short_answers_stay_with_their_question() -> None:
    import pypdfium2 as pdfium

    from app.papers.layout import (
        LINE_MM,
        PageIdentity,
        PaperInfo,
        QuestionLayout,
        plan_paper,
        render,
    )

    info = PaperInfo(title="Mock", subtitle="Form 5")
    # Filler pushes later questions near the foot of page 1, where they used to split.
    for filler_lines in range(10, 26):
        questions = [
            QuestionLayout(1, "1", "Explain.", 4, answer_lines=filler_lines),
            QuestionLayout(2, "2", "Write an equation.", 3, answer_lines=6),
            QuestionLayout(
                3, "3", "Draw the apparatus.", 4, "Section B", "drawing", answer_lines=14
            ),
            QuestionLayout(4, "4", "Discuss.", 10, answer_lines=40),
        ]
        plan = plan_paper(info, questions)
        by_question: dict[int, list[int]] = {}
        for box in plan.boxes:
            by_question.setdefault(box.question_id, []).append(box.page_number)
        long_answer = [b for b in plan.boxes if b.question_id == 4]
        for box in long_answer[:-1]:  # every piece left at the foot of a page
            assert box.height_mm >= 3 * LINE_MM - 0.01, filler_lines
        assert len(by_question[2]) == 1, filler_lines
        assert len(by_question[3]) == 1, filler_lines
        # The section heading is printed on the page of its first question, not left behind.
        pdf = render(plan, info, [PageIdentity(n + 1, None) for n in range(plan.page_count)])
        document = pdfium.PdfDocument(pdf)
        heading_pages = [
            n + 1
            for n in range(len(document))
            if "Section B" in document[n].get_textpage().get_text_range()
        ]
        document.close()
        assert heading_pages == by_question[3], filler_lines
        assert len(set(by_question[4])) >= 2  # long answers may continue overleaf


def test_a_document_reusing_a_deleted_documents_id_is_still_extracted(
    app: FastAPI, world: World
) -> None:
    """SQLite reuses the id of a deleted last row. Seen on the owner's machine: a question
    paper imported after deleting an exam showed "Finished" with nothing extracted, because
    its job key matched the deleted document's finished job (D-078)."""
    alice = ApiUser(app, "alice")
    text = Path(__file__).parents[2].joinpath("docs/pilot/chemistry.txt").read_bytes()

    def import_paper() -> tuple[int, dict[str, Any]]:
        exam = alice.post(
            "/api/exams",
            json={"class_id": world.class_a.id, "subject_code": "chemistry", "title": "Pilot"},
        ).json()
        url = f"/api/exams/{exam['id']}/scheme-documents?suffix=.txt&kind=question_paper"
        assert alice.post(url, content=text).status_code == 202
        run_jobs(app)
        return exam["id"], alice.get(f"/api/exams/{exam['id']}/scheme-documents").json()[0]

    first_exam, first = import_paper()
    assert first["status"] == "ready"
    assert alice.delete(f"/api/exams/{first_exam}").status_code == 204
    _, second = import_paper()
    assert second["id"] == first["id"]  # the id really is reused
    assert second["status"] == "ready"
    assert [q["label"] for q in second["proposal"]["questions"]][:2] == ["1(a)", "1(b)"]


def test_retired_job_keys_free_the_id_for_a_new_job(db: Session) -> None:
    from app.db.models import JobType
    from app.services import jobs

    old = jobs.enqueue(
        db, JobType.TRANSCRIBE_SCRIPT, {"script_id": 7}, "transcribe:7", max_attempts=1
    )
    jobs.enqueue(
        db, JobType.TRANSCRIBE_PAGE, {"page_id": 7}, "transcribe-page:7:90", max_attempts=1
    )
    jobs.retire_keys(db, ["transcribe:7"], ["transcribe-page:7:"])
    fresh = jobs.enqueue(
        db, JobType.TRANSCRIBE_SCRIPT, {"script_id": 7}, "transcribe:7", max_attempts=1
    )
    assert fresh.id != old.id
    assert old.idempotency_key.startswith("transcribe:7#retired-")
    assert (
        jobs.enqueue(
            db, JobType.TRANSCRIBE_PAGE, {"page_id": 7}, "transcribe-page:7:90", max_attempts=1
        ).idempotency_key
        == "transcribe-page:7:90"
    )


def _photographed_page(code: str, qr_mm: float, blur: float) -> Image.Image:
    """A white A4 page at 150 dpi with one QR code in its top-left corner, slightly blurred."""
    page = Image.new("RGB", (1240, 1754), "white")
    buffer = io.BytesIO()
    segno.make(code, error="m").save(buffer, kind="png", scale=1, border=0)
    side = round(qr_mm / 25.4 * 150)
    page.paste(
        Image.open(buffer).convert("RGB").resize((side, side), Image.Resampling.NEAREST), (90, 90)
    )
    return page.filter(ImageFilter.GaussianBlur(blur))


def test_a_small_blurred_qr_is_read_from_an_enlarged_corner() -> None:
    code = "MA1-2XWC4RJ3SPN7GYIH-UFZ3"
    page = _photographed_page(code, qr_mm=10.4, blur=1.2)
    plain = zxingcpp.read_barcodes(
        page, formats=zxingcpp.BarcodeFormats(zxingcpp.BarcodeFormat.QRCode)
    )
    assert plain == []  # the whole-page read gives up on it
    assert _read_qr(page)["texts"] == [code]


def test_a_photo_on_a_small_pdf_page_is_rendered_at_full_size(tmp_path: Path) -> None:
    # Phones and "merge to PDF" apps place a large photo on a 4 x 6 inch page.
    code = "MA1-2XWC4RJ3SPN7GYIH-UFZ3"
    photo = _photographed_page(code, qr_mm=26, blur=0)
    pdf = tmp_path / "photo.pdf"
    photo.save(pdf, "PDF", resolution=photo.height / 6)
    (tmp_path / "out").mkdir()
    manifest = render(
        pdf, tmp_path / "out", dpi=200, quality=85, max_pages=5, max_pixels=40_000_000
    )
    page = manifest["pages"][0]
    assert page["height"] >= 2338  # the long side of A4 at 200 dpi, not 6 inches at 200 dpi
    assert page["qr_texts"] == [code]


def test_candidate_crop_tracks_the_expected_upper_code_on_a_bordered_photo(tmp_path: Path) -> None:
    from app.services.candidates import header_strip
    from app.sheets.tokens import new_token, payload_for

    token = new_token()
    barcode = io.BytesIO()
    segno.make(payload_for(token), error="h", micro=False).save(barcode, kind="png", scale=4)
    photo = Image.new("RGB", (1500, 2250), "white")
    photo.paste(Image.open(barcode), (210, 307))
    # Digit and name markers are both outside the old fixed crop.
    photo.paste("red", (850, 342, 1080, 399))
    photo.paste("blue", (900, 449, 1190, 460))
    for turn in (0, 90, 180, 270):
        path = tmp_path / "rotated.png"
        photo.rotate(turn, expand=True).save(path)
        crop = Image.open(io.BytesIO(header_strip(path, turn, token)))
        assert (255, 0, 0) in set(crop.get_flattened_data())
        assert (0, 0, 255) in set(crop.get_flattened_data())
        other = Image.open(io.BytesIO(header_strip(path, turn, new_token())))
        assert (0, 0, 255) not in set(other.get_flattened_data())


def test_recover_master_requires_full_matching_code_and_never_assigns_on_retry(
    app: FastAPI, world: World, factory: Factory, settings: Settings
) -> None:
    from app.db.models import Exam, ExamStatus, Job
    from tests.scan_builder import answer_page

    alice = ApiUser(app, "alice")
    student = factory.student(world.class_a, "AAAAAA", "Ada Lovelace")
    exam_id = _ready_paper_exam(alice, world.class_a.id)["id"]
    base = f"/api/exams/{exam_id}"
    alice.post(f"{base}/paper/issue")
    master = render_pdf_pages(alice.get(f"{base}/paper.pdf").content)
    code = _read_qr(master[0])["texts"][0]
    upload_pdf(alice, exam_id, ScanBuilder().add(answer_page(1)).add(answer_page(2)).build())
    with app.state.sessionmaker() as db:
        page, child = list(db.scalars(select(Page).order_by(Page.source_page_index)))
        pid, cid = page.id, child.id
        db.get_one(Exam, exam_id).status = ExamStatus.MARKING
        page.is_cover = True
        page.unassigned_reason = UnassignedReason.QR_DAMAGED
        child.unassigned_reason = UnassignedReason.FOLLOWS_UNASSIGNED_COVER
        child.related_page_id = pid
        number = format_number(db.get_one(Student, student.id).candidate_number)
        db.commit()
    endpoint = f"{base}/pages/{pid}/reread"
    preview = f"/api/pages/{pid}/candidate-header"
    assert alice.get(preview).headers["cache-control"] == "private, no-store"
    assert ApiUser(app, "bruno").get(preview).status_code == 404
    for wrong in (
        {},
        {"code": code.split("-")[1], "page_number": 1},
        {"code": code, "page_number": 2},
    ):
        assert alice.post(endpoint, json=wrong).status_code == 409
    with FakeOllama() as fake:
        fake.default_reply = json.dumps({"candidate_number": number, "name": "Ada Lovelace"})
        local = settings.model_copy(update={"ai_backend": "ollama", "model_base_url": fake.url})
        app.state.settings = local
        try:
            assert alice.post(endpoint, json={"code": code, "page_number": 1}).status_code == 204
            assert alice.post(endpoint, json={}).status_code == 409
            run_jobs(app)
            with app.state.sessionmaker() as db:
                page = db.get_one(Page, pid)
                assert page.state == PageState.UNASSIGNED
                assert not page.is_cover
                assert page.identification_note == "confirm_match"
                assert page.suggested_student_id == student.id
                assert page.answer_sheet_id
                assert db.get_one(AnswerSheet, page.answer_sheet_id).page_number == 1
                assert db.get_one(Page, cid).related_page_id is None
                assert db.get_one(Page, cid).answer_sheet_id is None
                assert db.scalar(
                    select(Job).where(Job.idempotency_key == f"identify-candidate:page:{pid}")
                )
            assert alice.post(endpoint, json={"code": code, "page_number": 1}).status_code == 409
            assert alice.post(endpoint, json={}).status_code == 204
            run_jobs(app)
            assert len(fake.requests) == 2
            assert (
                alice.post(
                    f"{base}/pages/assign", json={"student_id": student.id, "page_ids": [pid]}
                ).status_code
                == 204
            )
            assert alice.post(endpoint, json={}).status_code == 409
            assert alice.get(preview).status_code == 404
        finally:
            app.state.settings = settings
