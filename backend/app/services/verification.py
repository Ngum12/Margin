"""Check the same pixels against the approved criteria. Scores are never voted through."""

from collections.abc import Callable
from dataclasses import replace
from typing import Any

from app.ai.types import PointProposal
from app.db.models import ErrorCategory

CUTOFF = 0.95
VERSION = "openai-box-v2"
Reading = tuple[PointProposal, ...]


def _unclear(p: PointProposal) -> bool:
    return (
        p.error_category == ErrorCategory.TRANSCRIPTION_UNCERTAIN
        or "[?]" in p.evidence
        or "[!]" in p.evidence
    )


def verify(first: Reading, second: Reading, check: Callable[[], Reading]) -> Reading:
    """A third blind check is useful for a zero, omissions and differences of reason.
    Preserve numerical splits and obscured work for the teacher even after a third read.
    """
    zero = not any(p.awarded_marks for p in first)
    extra = zero or any(
        a.error_category == ErrorCategory.OMITTED
        or a.error_category != b.error_category
        or min(a.confidence, b.confidence) < CUTOFF
        for a, b in zip(first, second, strict=True)
        if not (_unclear(a) or _unclear(b)) and a.awarded_marks == b.awarded_marks
    )
    reads = [first, second]
    if extra and any(
        not (_unclear(a) or _unclear(b)) and a.awarded_marks == b.awarded_marks
        for a, b in zip(first, second, strict=True)
    ):
        reads.append(check())
    return tuple(_point(group, zero) for group in zip(*reads, strict=True))


def _point(group: tuple[PointProposal, ...], zero: bool) -> PointProposal:
    reason = "verified"
    if any(_unclear(p) for p in group):
        reason = "unreadable"
    elif len({p.awarded_marks for p in group}) > 1:
        reason = "split"
    elif any(p.confidence < CUTOFF for p in group):
        reason = "confidence"
    elif zero and len(group) != 3:
        reason = "zero"
    # An omission and a wrong answer sometimes describe the same lost point.
    # Choose a reason only with at least two matching, high-confidence readings.
    match = [p for p in group if sum(q.error_category == p.error_category for q in group) >= 2]
    if not match and reason == "verified":
        reason = "reason"
    chosen = (match or list(group))[0]
    trace: dict[str, Any] = {
        "status": reason,
        "checks": [
            {
                "marks": None if _unclear(p) else p.awarded_marks,
                "category": p.error_category.value,
                "confidence": p.confidence,
            }
            for p in group
        ],
    }
    if reason != "verified":
        return replace(
            chosen,
            confidence=0.0,
            error_category=ErrorCategory.TRANSCRIPTION_UNCERTAIN,
            evidence=" / ".join(dict.fromkeys(p.evidence for p in group)),
            verification=trace,
        )
    # Require every reading to agree on a small ink neighbourhood. A score can
    # still be sound while its location is unclear, e.g. credit for a whole proof.
    coords = [p.target for p in group if p.target is not None]
    if (
        len(coords) == len(group)
        and all(p.error_category == chosen.error_category for p in group)
        and chosen.error_category != ErrorCategory.OMITTED
    ):
        regions, xs, ys = zip(*coords, strict=True)
        if len(set(regions)) == 1 and max(xs) - min(xs) <= 25 and max(ys) - min(ys) <= 40:
            trace["anchor"] = {
                "region": regions[0],
                "x": round(sum(xs) / len(xs)),
                "y": round(sum(ys) / len(ys)),
            }
    return replace(chosen, confidence=min(p.confidence for p in group), verification=trace)
