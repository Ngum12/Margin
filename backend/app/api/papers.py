"""Question papers: settings, live preview, issuing, printing, figures and typed codes."""

from fastapi import APIRouter, Request, Response
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from sqlalchemy import select

from app.api.deps import AppSettings, CurrentUser, DbSession
from app.db.models import PrintJob
from app.errors import NotFoundError, PayloadTooLargeError
from app.schemas.paper import CodeLookupOut, PaperOut, PaperSettings
from app.services import answer_sheets, candidates, paper_text, papers
from app.services.access import get_visible_exam

router = APIRouter(tags=["papers"])


@router.get("/exams/{exam_id}/paper")
def paper(exam_id: int, db: DbSession, actor: CurrentUser, settings: AppSettings) -> PaperOut:
    return papers.describe(db, actor, exam_id, settings)


@router.put("/exams/{exam_id}/paper")
def update(
    exam_id: int, body: PaperSettings, db: DbSession, actor: CurrentUser, settings: AppSettings
) -> PaperOut:
    papers.update_settings(db, actor, exam_id, body)
    return papers.describe(db, actor, exam_id, settings)


@router.get("/exams/{exam_id}/paper/preview")
def preview(
    exam_id: int, db: DbSession, actor: CurrentUser, settings: AppSettings
) -> dict[str, object]:
    folder, names = papers.preview_images(db, actor, exam_id, settings)
    version = folder.parent.name
    return {
        "version": version,
        "pages": [
            f"/api/exams/{exam_id}/paper/preview/{version}/{index}.png"
            for index in range(len(names))
        ],
    }


@router.get("/exams/{exam_id}/paper/preview/{version}/{index}.png")
def preview_page(
    exam_id: int,
    version: str,
    index: int,
    db: DbSession,
    actor: CurrentUser,
    settings: AppSettings,
) -> FileResponse:
    get_visible_exam(db, actor, exam_id)
    if len(version) != 24 or not all(c in "0123456789abcdef" for c in version):
        raise NotFoundError("Page")
    folder = settings.data_dir / "paper-previews" / str(exam_id) / version
    index_file = folder / "pages.txt"
    names = index_file.read_text(encoding="utf-8").split() if index_file.is_file() else []
    if not 0 <= index < len(names):
        raise NotFoundError("Page")
    return FileResponse(
        folder / "pages" / names[index],
        media_type="image/jpeg" if names[index].endswith(".jpg") else "image/png",
        headers={"Cache-Control": "private, max-age=3600"},
    )


@router.get("/exams/{exam_id}/paper/preview.pdf")
def preview_pdf(exam_id: int, db: DbSession, actor: CurrentUser, settings: AppSettings) -> Response:
    return Response(
        papers.preview_pdf(db, actor, exam_id, settings),
        media_type="application/pdf",
        headers={
            "Content-Disposition": 'inline; filename="margin-paper-preview.pdf"',
            "Cache-Control": "no-store",
        },
    )


@router.post("/exams/{exam_id}/paper/issue")
def issue(exam_id: int, db: DbSession, actor: CurrentUser, settings: AppSettings) -> PaperOut:
    return papers.issue(db, actor, exam_id, settings)


@router.get("/exams/{exam_id}/paper.pdf")
def paper_pdf(exam_id: int, db: DbSession, actor: CurrentUser, settings: AppSettings) -> Response:
    return Response(
        papers.issued_pdf(db, actor, exam_id, settings),
        media_type="application/pdf",
        headers={
            "Content-Disposition": 'attachment; filename="margin-question-paper.pdf"',
            "Cache-Control": "no-store",
        },
    )


class PrintIn(BaseModel):
    request_key: str = Field(min_length=16, max_length=64, pattern=r"^[a-zA-Z0-9-]+$")


@router.post("/exams/{exam_id}/paper/print", status_code=201)
def print_paper(
    exam_id: int, body: PrintIn, db: DbSession, actor: CurrentUser, settings: AppSettings
) -> dict[str, object]:
    exam = get_visible_exam(db, actor, exam_id)
    job = db.scalar(
        select(PrintJob).where(PrintJob.request_key == f"{actor.id}:{body.request_key}")
    )
    if job is None:
        content = papers.issued_pdf(db, actor, exam.id, settings)
        job = answer_sheets.queue_document(db, actor, exam, content, body.request_key, settings)
    if job.exam_id != exam.id:
        raise NotFoundError("Document")
    return {"id": job.id, "status": job.status}


@router.post("/exams/{exam_id}/paper/scheme-draft", status_code=202)
def scheme_draft(
    exam_id: int, db: DbSession, actor: CurrentUser, settings: AppSettings
) -> dict[str, object]:
    from app.api.scheme_documents import output

    return output(db, paper_text.request_scheme_draft(db, actor, exam_id, settings))


@router.post("/exams/{exam_id}/figures", status_code=201)
async def add_figure(
    exam_id: int, request: Request, db: DbSession, actor: CurrentUser, settings: AppSettings
) -> dict[str, str]:
    get_visible_exam(db, actor, exam_id)
    body = bytearray()
    async for chunk in request.stream():
        body.extend(chunk)
        if len(body) > papers.MAX_FIGURE_BYTES:
            raise PayloadTooLargeError("Picture exceeds limit")
    name = papers.save_figure(db, actor, exam_id, bytes(body), settings)
    return {"figure": name, "url": f"/api/exams/{exam_id}/figures/{name}"}


@router.get("/exams/{exam_id}/figures/{name}")
def figure(
    exam_id: int, name: str, db: DbSession, actor: CurrentUser, settings: AppSettings
) -> FileResponse:
    return FileResponse(
        papers.figure_file(db, actor, exam_id, name, settings),
        media_type="image/png",
        headers={"Cache-Control": "private, max-age=86400"},
    )


@router.get("/sheet-codes/{code}")
def lookup(code: str, db: DbSession, actor: CurrentUser) -> CodeLookupOut:
    sheet = papers.lookup_code(db, actor, code[:40])
    exam = get_visible_exam(db, actor, sheet.exam_id)
    return CodeLookupOut(
        exam_id=exam.id,
        exam_title=exam.title,
        page_number=sheet.page_number,
        layout=sheet.layout,
        student_id=sheet.student_id,
    )


@router.get("/exams/{exam_id}/paper/boxes.json")
def boxes(exam_id: int, db: DbSession, actor: CurrentUser) -> dict[str, object]:
    """The issued paper's answer boxes, for `app.cli evaluate --paper-boxes`."""
    from dataclasses import asdict

    from app.db.models import PaperBox
    from app.services.box_reading import exam_boxes

    get_visible_exam(db, actor, exam_id)
    numbers = sorted(
        set(db.scalars(select(PaperBox.page_number).where(PaperBox.exam_id == exam_id)))
    )
    return {"pages": {str(n): [asdict(box) for box in exam_boxes(db, exam_id, n)] for n in numbers}}


@router.get("/exams/{exam_id}/paper/matching")
def matching(exam_id: int, db: DbSession, actor: CurrentUser) -> dict[str, int]:
    get_visible_exam(db, actor, exam_id)
    return candidates.match_summary(db, exam_id)
