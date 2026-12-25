"""Check the same pixels against the approved criteria. Scores are never voted through."""

import re
from collections.abc import Callable
from dataclasses import replace
from typing import Any

from app.ai.types import PointProposal
from app.db.models import ErrorCategory
from app.services import handwriting

CUTOFF = 0.95
VERSION = "openai-box-v9"
Reading = tuple[PointProposal, ...]


def _unclear(p: PointProposal) -> bool:
    return (
        p.error_category == ErrorCategory.TRANSCRIPTION_UNCERTAIN
        or "[?]" in p.evidence
        or "[!]" in p.evidence
    )


def verify(
    first: Reading, second: Reading, check: Callable[[], Reading], *, visual: bool = False
) -> Reading:
    """A third blind check is useful for a zero, omissions and differences of reason.
    Preserve numerical splits and obscured work for the teacher even after a third read.
    """
    zero = not any(p.awarded_marks for p in first)
    extra = (
        visual
        or zero
        or any(
            a.error_category == ErrorCategory.OMITTED
            or a.error_category != b.error_category
            or min(a.confidence, b.confidence) < CUTOFF
            for a, b in zip(first, second, strict=True)
            if not (_unclear(a) or _unclear(b)) and a.awarded_marks == b.awarded_marks
        )
    )
    reads = [first, second]
    if extra and any(
        not (_unclear(a) or _unclear(b)) and a.awarded_marks == b.awarded_marks
        for a, b in zip(first, second, strict=True)
    ):
        reads.append(check())
    return tuple(_point(group, zero) for group in zip(*reads, strict=True))


def local_agreement(xs: tuple[int, ...], ys: tuple[int, ...], *, correct: bool) -> bool:
    # A cross can implicate the next digit. Require a tighter consensus than for credit.
    # Ten thousandths of a 168 mm wide answer is 1.68 mm.
    dx, dy = (25, 40) if correct else (10, 18)
    return max(xs) - min(xs) <= dx and max(ys) - min(ys) <= dy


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
    if any(p.continued for p in group):
        # v10.1 (G-D02-1): any read seeing a continuation note keeps the link open.
        trace["continued"] = True
    if any(p.method for p in group):
        # v10.1 (G-D02-4): the student's own words, per read, never the model's explanation.
        trace["student_text"] = [p.student_text for p in group]
        if any(p.method == "other" for p in group):
            trace["method"] = "other"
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
        if len(set(regions)) == 1 and local_agreement(
            xs, ys, correct=chosen.error_category == ErrorCategory.CORRECT
        ):
            trace["anchor"] = {
                "region": regions[0],
                "x": round(sum(xs) / len(xs)),
                "y": round(sum(ys) / len(ys)),
            }
    return replace(chosen, confidence=min(p.confidence for p in group), verification=trace)


HOLD_REASONS = (
    "illegible_handwriting",
    "obscured_evidence",
    "contradictory_decisions",
    "ambiguous_geometry",
    "missing_information",
    "low_confidence",
    "cropping_problem",
    "incomplete_model_response",
)


def hold_reason(trace: dict[str, Any] | None) -> str | None:
    """v9: the real cause of a held point, for the teacher. Never changes the hold.

    Spatial risk is the most specific cause and is reported first. Page registration,
    identity and positioning are reported by the scan tray and the pen plan, not here.
    """
    if not trace or trace.get("status") == "verified":
        return None
    risk = trace.get("risk")
    status = trace.get("status")
    if risk == "occluded":
        return "obscured_evidence"
    if risk in ("competing_geometry", "unclear_label"):
        return "ambiguous_geometry"
    if risk == "incomplete_view":
        return "cropping_problem"
    return {
        "unreadable": "illegible_handwriting",
        "split": "contradictory_decisions",
        "reason": "contradictory_decisions",
        "confidence": "low_confidence",
        "zero": "missing_information",
        "ambiguous": "ambiguous_geometry",
    }.get(str(status), "incomplete_model_response")


def _extra(checks: list[dict[str, Any]]) -> int:
    if len(checks) != 3 or not all(
        c.get("category") == "correct" and c.get("marks") == 1 and 0.85 <= c["confidence"] <= 1
        for c in checks
    ):
        return 0
    weak = [c for c in checks if c["confidence"] < CUTOFF]
    if len(weak) == 1:
        return 1
    if len(weak) == 2 and min(c["confidence"] for c in weak) >= 0.90:
        return 2
    return 0


def _supported(trace: dict[str, Any]) -> bool:
    return bool(
        trace.get("visual_audit") is True
        and trace.get("risk") == "clear"
        and trace.get("relation") == "supported"
        and all(
            c["category"] == "correct" and c["marks"] == 1 and CUTOFF <= c["confidence"] <= 1
            for c in trace.get("checks", [])[3:]
        )
    )


def eligible_recheck(trace: dict[str, Any]) -> bool:
    """Only clear, unanimous credit. A weak follow-up is final and stays held."""
    checks = trace.get("checks", [])
    return bool(
        trace.get("status") == "confidence"
        and _supported(trace)
        and (len(checks) == 3 or (len(checks) == 4 and trace.get("focused") is True))
        and 3 + _extra(checks[:3]) > len(checks)
    )


def corroborated(trace: dict[str, Any]) -> bool:
    checks = trace.get("checks", [])
    return bool(
        trace.get("status") == "verified"
        and trace.get("focused") is True
        and len(checks) in (4, 5)
        and _supported(trace)
        and len(checks) == 3 + _extra(checks[:3])
    )


def resolve(
    point: PointProposal, follow: PointProposal, note: tuple[str | None, str, str | None]
) -> PointProposal:
    """Keep the original checks. A fresh read cannot override a split or unclear feature."""
    tr = dict(point.verification or {})
    if not eligible_recheck(tr):
        return point
    relation, evidence, risk = note
    tr["focused"] = True
    if follow.continued:
        tr["continued"] = True
    if follow.method:
        tr["student_text"] = [*tr.get("student_text", []), follow.student_text]
        if follow.method == "other":
            tr["method"] = "other"
    tr["spatial_evidence"] = str(tr.get("spatial_evidence", "")) + " / " + evidence
    tr["checks"] = [
        *tr["checks"],
        {
            "category": follow.error_category.value,
            "marks": None if _unclear(follow) else follow.awarded_marks,
            "confidence": follow.confidence,
        },
    ]
    tr["risk"] = risk
    tr["relation"] = relation
    tr.pop("anchor", None)
    tr["status"] = "verified"
    if not corroborated(tr):
        tr["status"] = (
            "ambiguous"
            if risk != "clear"
            else "unreadable"
            if _unclear(follow)
            else "split"
            if follow.awarded_marks != 1
            else "confidence"
        )
        return replace(point, verification=tr)
    # Report the minimum of the three qualifying reads. Each lower reading is
    # still shown in the review and is never used to place a local sign.
    score = min(c["confidence"] for c in tr["checks"] if c["confidence"] >= CUTOFF)
    return replace(follow, confidence=score, verification=tr, target=None)


def compact_error(trace: dict[str, Any], targets: list[tuple[int, int, int] | None]) -> None:
    """Retain a narrow candidate for pixel corroboration on a single text row."""
    checks = trace.get("checks", [])
    if (
        "anchor" in trace
        or trace.get("status") != "verified"
        or trace.get("visual_audit")
        or len(checks) not in (2, 3)
        or len(targets) != len(checks)
        or not all(
            c["category"] in ("conceptual_error", "language_expression")
            and c["marks"] == 0
            and c["confidence"] >= CUTOFF
            for c in checks
        )
        or not any(sum(y["category"] == x["category"] for y in checks) >= 2 for x in checks)
    ):
        return
    coords = [t for t in targets if t is not None and t[0] == 1]
    if len(coords) != len(targets):
        return
    _, xs, ys = zip(*coords, strict=True)
    if len({c["category"] for c in checks}) > 1 and not local_agreement(xs, ys, correct=False):
        return
    width, height = max(xs) - min(xs), max(ys) - min(ys)
    # Wider spans require a nearly level baseline and a continuous strip in the scan.
    if (width <= 32 and height <= 26) or (
        width <= 49 and height <= 6 and len({c["category"] for c in checks}) == 1
    ):
        trace["anchor"] = {
            "region": 1,
            "x": round(sum(xs) / len(xs)),
            "y": round(sum(ys) / len(ys)),
            "ink_span": [min(xs), min(ys), max(xs), max(ys)],
            "reads": [[x, y] for x, y in zip(xs, ys, strict=True)],
        }


def diagram_anchor(trace: dict[str, Any], targets: list[tuple[int, int, int] | None]) -> None:
    """Only for credit. Require the magnified view plus one close independent target."""
    checks = trace.get("checks", [])
    if (
        "anchor" in trace
        or trace.get("status") != "verified"
        or not trace.get("visual_audit")
        or trace.get("relation") != "supported"
        or trace.get("risk") != "clear"
        or len(checks) != 3
        or len(targets) != 3
        or not all(
            c["category"] == "correct" and c["confidence"] >= CUTOFF and c["marks"] == 1
            for c in checks
        )
        or not all(t and t[0] == 1 for t in targets)
    ):
        return
    audit = targets[-1]
    if not audit:
        return
    _, x, y = audit
    if any(t and abs(t[1] - x) <= 16 and abs(t[2] - y) <= 24 for t in targets[:2]):
        trace["anchor"] = {"region": 1, "x": x, "y": y, "audit_pair": True}


EXPLICIT = ("conceptual_error", "language_expression")


def feature_candidate(
    trace: dict[str, Any], targets: list[tuple[int, int, int] | None], *, relation: bool
) -> None:
    """v9: keep independent read coordinates for a drawn error, for the planner only.

    The grade is already unanimous, confident and contradicted by the magnified audit. The
    planner must resolve these reads to one inked feature in the crop. ``relation`` marks a
    rule about two named features, whose error can be shown at either of them.
    """
    checks = trace.get("checks", [])
    if (
        "anchor" in trace
        or trace.get("status") != "verified"
        or trace.get("visual_audit") is not True
        or trace.get("relation") != "contradicted"
        or trace.get("risk") != "clear"
        or trace.get("focused")
        or len(checks) != 3
        or len(targets) != 3
        or not all(
            c["marks"] == 0 and c["category"] in EXPLICIT and CUTOFF <= c["confidence"] <= 1
            for c in checks
        )
    ):
        return
    reads = [(t[1], t[2]) for t in targets if t is not None and t[0] == 1]
    if len(reads) < 2 or len(reads) != sum(t is not None for t in targets):
        return
    xs = sorted(x for x, _ in reads)
    ys = sorted(y for _, y in reads)
    trace["anchor"] = {
        "region": 1,
        "x": xs[(len(xs) - 1) // 2],
        "y": ys[(len(ys) - 1) // 2],
        "reads": [list(r) for r in reads],
        "source": "reads",
        "feature": True,
        "relation_pair": relation,
    }


def word_candidate(
    trace: dict[str, Any],
    targets: list[tuple[int, int, int] | None],
    notes: list[str] | None = None,
) -> None:
    """v8: keep independent read coordinates for a written deduction, for the planner only.

    The grade is already settled by the checks. Category labels for an explicit error may
    differ between reads (conceptual versus language); they still name the same written
    token. The planner must resolve these reads to one word or short phrase in the scan.
    Omitted reads contribute no location. No location is invented.
    """
    checks = trace.get("checks", [])
    if (
        "anchor" in trace
        or trace.get("status") != "verified"
        or trace.get("visual_audit")
        or trace.get("focused")
        or trace.get("risk", "clear") != "clear"
        or len(checks) not in (2, 3)
        or len(targets) != len(checks)
        or not all(c["marks"] == 0 and CUTOFF <= c["confidence"] <= 1 for c in checks)
        or not all(c["category"] in (*EXPLICIT, "omitted") for c in checks)
    ):
        return
    reads = []
    quoted: list[list[str]] = []
    if notes is not None and len(notes) != len(targets):
        notes = None
    for i, (c, t) in enumerate(zip(checks, targets, strict=True)):
        if c["category"] == "omitted":
            if t is not None:
                return  # An omission cannot also point at written ink.
            continue
        if t is not None:
            if t[0] != 1:
                return
            reads.append((t[1], t[2]))
            if notes is not None:
                quoted.append(handwriting.quotes(notes[i]))
    if len(reads) < 2 or sum(c["category"] in EXPLICIT for c in checks) * 2 <= len(checks):
        return
    xs = sorted(x for x, _ in reads)
    ys = sorted(y for _, y in reads)
    if xs[-1] - xs[0] > 300 or ys[-1] - ys[0] > 150:
        return
    trace["anchor"] = {
        "region": 1,
        "x": xs[(len(xs) - 1) // 2],
        "y": ys[(len(ys) - 1) // 2],
        "reads": [list(r) for r in reads],
        "source": "reads",  # No consensus point. Only a pixel-agreed token may be used.
    }
    if notes is not None:
        # v9: each reading's own quotes. The planner needs them to check that a multi-word
        # span is the phrase the readings named, not a neighbouring correct word.
        trace["anchor"]["quotes"] = quoted


def refine_error(
    trace: dict[str, Any],
    targets: list[tuple[int, int, int] | None],
    evidence: str,
    notes: list[str] | None = None,
) -> None:
    """Keep score consensus separate from localization. Never fill in absent evidence."""
    _refine_v7(trace, targets, evidence)
    if "anchor" not in trace:
        word_candidate(trace, targets, notes)


def _refine_v7(
    trace: dict[str, Any], targets: list[tuple[int, int, int] | None], evidence: str
) -> None:
    anchor = trace.get("anchor")
    if (
        anchor
        and "ink_span" in anchor
        and re.search(r'["“][^"”\n]{0,16}\d[^"”\n]{0,16}["”]', evidence)
    ):
        anchor["expression"] = True
    checks = trace.get("checks", [])
    if (
        "anchor" in trace
        or trace.get("status") != "verified"
        or len(checks) != 3
        or len(targets) != 3
        or trace.get("risk", "clear") != "clear"
        or not all(c["marks"] == 0 and CUTOFF <= c["confidence"] <= 1 for c in checks)
    ):
        return
    coords = []
    kinds = set()
    for c, t in zip(checks, targets, strict=True):
        if c["category"] == "omitted" and t is None:
            continue
        if c["category"] not in {"conceptual_error", "language_expression"} or not t or t[0] != 1:
            return
        kinds.add(c["category"])
        coords.append(t)
    if len(coords) < 2 or len(kinds) != 1:
        return
    _, xs, ys = zip(*coords, strict=True)
    if trace.get("visual_audit") and (
        trace.get("relation") != "contradicted" or targets[-1] is None
    ):
        return
    if local_agreement(xs, ys, correct=False):
        trace["anchor"] = {
            "region": 1,
            "x": round(sum(xs) / len(xs)),
            "y": round(sum(ys) / len(ys)),
            "explicit_pair": True,
            "reads": [[x, y] for x, y in zip(xs, ys, strict=True)],
        }
        return
    if trace.get("visual_audit") or len(coords) != 3:
        return
    # A pair on the same token plus a third within a short quoted expression.
    # The page planner must still check the underlying row for ink and gaps.
    quotes = re.findall(r'["“]([^"”\\\n]{2,60})["”]', evidence)
    if not quotes or max(ys) - min(ys) > 36 or max(xs) - min(xs) > 145:
        return
    ordered = sorted(coords, key=lambda t: t[1])
    _, x, y = ordered[1]
    close = [t for t in (ordered[0], ordered[2]) if abs(t[1] - x) <= 12 and abs(t[2] - y) <= 24]
    if close:
        other = min(close, key=lambda t: abs(t[1] - x) + abs(t[2] - y))
        x, y = round((x + other[1]) / 2), round((y + other[2]) / 2)
    elif max(ys) - min(ys) > 14 or not any(len(q.split()) >= 3 for q in quotes):
        return
    trace["anchor"] = {"region": 1, "x": x, "y": y, "phrase": [min(xs), min(ys), max(xs), max(ys)]}
