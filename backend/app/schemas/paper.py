"""Question paper settings and responses."""

from typing import Literal

from pydantic import Field

from app.schemas.common import ApiModel, LongText, ShortText

PaperMode = Literal["master", "named"]


class PaperSettings(ApiModel):
    # "master": one photocopy master; students write their candidate number on every page.
    # "named": one printed copy per student with their name and a per-student code.
    mode: PaperMode = "master"
    heading: ShortText = ""  # e.g. the school and the examination session
    instructions: LongText = ""
    duration_minutes: int | None = Field(default=None, ge=1, le=600)
    show_marks: bool = True
    continuation_sheets: int = Field(default=2, ge=0, le=50)


class PaperOut(ApiModel):
    settings: PaperSettings
    pages: int
    issued: bool
    issued_mode: PaperMode | None
    editable: bool
    boxes: int


class CodeLookupOut(ApiModel):
    exam_id: int
    exam_title: str
    page_number: int
    layout: str
    student_id: int | None
