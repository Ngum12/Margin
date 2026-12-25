"""v9 component-level evidence for drawings. Never used to award or remove a mark.

Two parts:

* ``Feature`` and ``assess`` describe one criterion as independently assessable parts:
  what is required, what was observed, where, its geometry, visibility, connectivity,
  confidence, contradictions and supporting evidence. A hidden part blocks only the
  criteria that depend on it. Nothing hidden is ever assumed correct.
* ``locate_feature`` resolves independent reading coordinates to one drawn feature in the
  exact crop the readers saw, using local ink connectivity measured in millimetres.

Input is model observations and crop pixels only. No rubric answer, expected score,
script identity or reference region enters here.
"""

import io
import math
from collections import deque
from dataclasses import dataclass

from PIL import Image, ImageFilter

INK = 140  # Same threshold as handwriting.py: printed guides are light grey.
SNAP_MM = 1.2  # A reading must touch ink within this distance.
AGREE_MM = 3.0  # Readings on one feature lie within this distance of each other.
LOCAL_MM = 4.0  # Connectivity is tested inside this radius, not along the whole circuit.
APART_MM = 6.0  # A second feature of a relation must be clearly separate.

VISIBILITY = ("visible", "partial", "hidden", "absent")
CONNECTIVITY = ("joined", "gap", "not_applicable", "unknown")


MEETS = ("yes", "no", "unknown")
NAME = 40


@dataclass(frozen=True)
class Feature:
    """One independently assessable part of a criterion, as one reading observed it.

    ``needed`` says whether this criterion depends on the part. A hidden part that this
    criterion does not need is recorded, never assumed correct, and never credited.
    """

    name: str
    needed: bool
    visibility: str  # visible, partial, hidden or absent
    meets: str  # yes, no or unknown: does the observed part satisfy the requirement?
    confidence: float
    connectivity: str = "not_applicable"
    evidence: str = ""
    region: tuple[int, int, int, int] | None = None  # crop 0..1000 frame
    geometry: str | None = None
    contradictions: tuple[str, ...] = ()
    ambiguity: str | None = None


@dataclass(frozen=True)
class Assessment:
    """Whether a criterion can be decided from the parts it needs, and why not if not."""

    decidable: bool
    satisfied: bool | None
    reason: str
    blocking: tuple[str, ...] = ()


def assess(features: list[Feature], cutoff: float = 0.95) -> Assessment:
    """Decide a criterion only from the parts it needs. A hidden part is never assumed.

    A needed part that is visible and clearly fails decides the criterion as not met,
    because every needed part is required. A needed part that is hidden, partial,
    ambiguous, contradicted, unknown or below ``cutoff`` otherwise blocks a decision.
    An ``absent`` part is a decidable failure, not a hidden success.
    """
    needed = [f for f in features if f.needed]
    if not needed:
        return Assessment(False, None, "missing_information")
    if any(
        f.visibility not in VISIBILITY or f.connectivity not in CONNECTIVITY or f.meets not in MEETS
        for f in needed
    ):
        return Assessment(False, None, "incomplete_model_response")
    contradicted = tuple(f.name for f in needed if f.contradictions)
    if contradicted:
        return Assessment(False, None, "contradictory_observations", contradicted)
    sure = [f for f in needed if cutoff <= f.confidence <= 1 and not f.ambiguity]
    failing = [
        f
        for f in sure
        if (f.visibility in ("visible", "absent") and f.meets == "no")
        or (f.visibility == "visible" and f.connectivity == "gap")
    ]
    if failing:
        reason = (
            "missing_component"
            if any(f.visibility == "absent" for f in failing)
            else "broken_connection"
            if any(f.connectivity == "gap" for f in failing)
            else "requirement_not_met"
        )
        return Assessment(True, False, reason, tuple(f.name for f in failing))
    hidden = tuple(f.name for f in needed if f.visibility in ("hidden", "partial"))
    if hidden:
        return Assessment(False, None, "obscured_evidence", hidden)
    ambiguous = tuple(
        f.name for f in needed if f.ambiguity or f.meets == "unknown" or f.connectivity == "unknown"
    )
    if ambiguous:
        return Assessment(False, None, "ambiguous_geometry", ambiguous)
    weak = tuple(f.name for f in needed if not cutoff <= f.confidence <= 1)
    if weak:
        return Assessment(False, None, "low_confidence", weak)
    if any(f.visibility == "absent" for f in needed):
        return Assessment(True, False, "missing_component")
    return Assessment(True, True, "observed")


COMPONENT_ITEM: dict[str, object] = {
    "type": "object",
    "additionalProperties": False,
    "required": ["name", "needed", "visibility", "meets", "connectivity", "confidence"],
    "properties": {
        "name": {"type": "string", "description": "Short name of one drawn part."},
        "needed": {
            "type": "boolean",
            "description": "True only if THIS criterion requires this part.",
        },
        "visibility": {"type": "string", "enum": list(VISIBILITY)},
        "meets": {
            "type": "string",
            "enum": list(MEETS),
            "description": "Does the visible part satisfy this criterion? unknown if hidden.",
        },
        "connectivity": {"type": "string", "enum": list(CONNECTIVITY)},
        "confidence": {"type": "number"},
    },
}

COMPONENT_PROMPT = (
    "For drawings list in components each independently assessable part this criterion "
    "names, plus any obscured part nearby. Mark needed true only for parts this criterion "
    "itself requires. A hidden part is never correct: use visibility hidden and meets "
    "unknown. Set risk to occluded only if a needed part is hidden. "
)


def parse_components(value: object) -> list[Feature] | None:
    """Model components as Features. Anything malformed is ignored as a whole."""
    if not isinstance(value, list) or not 1 <= len(value) <= 6:
        return None
    out = []
    for item in value:
        if not isinstance(item, dict) or set(item) != set(COMPONENT_ITEM["required"]):  # type: ignore[call-overload]
            return None
        name, needed, vis, meets = item["name"], item["needed"], item["visibility"], item["meets"]
        conn, conf = item["connectivity"], item["confidence"]
        if (
            not isinstance(name, str)
            or not 1 <= len(name.strip()) <= NAME
            or type(needed) is not bool
            or vis not in VISIBILITY
            or meets not in MEETS
            or conn not in CONNECTIVITY
            or type(conf) not in (int, float)
            or not 0 <= conf <= 1
        ):
            return None
        out.append(Feature(name.strip(), needed, vis, meets, float(conf), conn))
    return out


def component_risk(holistic: str, parts: list[Feature] | None, full: bool) -> str:
    """Combine the reading's own risk with its parts. Parts never invent credit.

    Without parts the holistic risk stands (earlier traces and replays). Parts can always
    make a reading stricter. They relax a holistic ``occluded`` only when every needed part
    is visible and decided at or above the cutoff, the decision matches the score, and
    each hidden part is one this criterion does not need.
    """
    if parts is None:
        return holistic
    result = assess(parts)
    if result.decidable and result.satisfied is not None and result.satisfied != full:
        return "competing_geometry"  # The score contradicts its own observed parts.
    if not result.decidable:
        if result.reason == "obscured_evidence":
            return "occluded"
        if result.reason in ("ambiguous_geometry", "contradictory_observations"):
            return "competing_geometry"
        return holistic  # Low part confidence is already governed by the score's cutoff.
    if holistic == "occluded" and any(not f.needed and f.visibility == "hidden" for f in parts):
        return "clear"
    return holistic


@dataclass(frozen=True)
class FeatureLocation:
    """An agreed drawn feature in the crop's 0..1000 frame, or the reason for refusal."""

    centre: tuple[int, int] | None
    reason: str
    reads: int = 0


def _mask(gray: Image.Image, inset: int) -> tuple[list[bool], int, int]:
    w, h = gray.size
    # Bridge one-pixel JPEG breaks along a drawn stroke without joining separate strokes.
    dark = gray.point(lambda v: 255 if v < INK else 0).filter(ImageFilter.MaxFilter(3))
    data = dark.tobytes()
    flags = [
        bool(data[y * w + x]) and inset <= x < w - inset and inset <= y < h - inset
        for y in range(h)
        for x in range(w)
    ]
    return flags, w, h


def _snap(
    flags: list[bool], w: int, h: int, x: float, y: float, radius: float
) -> tuple[int, int] | None:
    best: tuple[float, int, int] | None = None
    r = math.ceil(radius)
    for v in range(max(0, round(y) - r), min(h, round(y) + r + 1)):
        for u in range(max(0, round(x) - r), min(w, round(x) + r + 1)):
            if flags[v * w + u]:
                d = math.hypot(u - x, v - y)
                if d <= radius and (best is None or d < best[0]):
                    best = (d, u, v)
    return (best[1], best[2]) if best else None


def _connected(
    flags: list[bool], w: int, h: int, a: tuple[int, int], b: tuple[int, int], radius: float
) -> bool:
    """Is there an ink path from a to b inside a disc around their midpoint?"""
    cx, cy = (a[0] + b[0]) / 2, (a[1] + b[1]) / 2
    seen = {a}
    queue = deque([a])
    while queue:
        x, y = queue.popleft()
        if (x, y) == b:
            return True
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                u, v = x + dx, y + dy
                if (
                    (u, v) not in seen
                    and 0 <= u < w
                    and 0 <= v < h
                    and flags[v * w + u]
                    and math.hypot(u - cx, v - cy) <= radius
                ):
                    seen.add((u, v))
                    queue.append((u, v))
    return False


def locate_feature(
    gray: Image.Image, px_per_mm: float, reads: list[tuple[int, int]], *, relation: bool
) -> FeatureLocation:
    """Agree on one drawn feature from independent readings, or refuse.

    Every reading must touch ink. Readings agree when they are close in millimetres and
    joined by ink locally. With ``relation`` (a rule about two named features, such as
    two map labels), a tight majority on one feature is accepted only when each other
    reading lies on a clearly separate inked feature, never on blank paper.
    """
    if len(reads) < 2:
        return FeatureLocation(None, "single_read")
    gray = gray.convert("L")
    w, h = gray.size
    mm = max(1.0, px_per_mm)
    flags, w, h = _mask(gray, max(3, round(0.5 * mm)))
    points = []
    for rx, ry in reads:
        hit = _snap(flags, w, h, rx * w / 1000, ry * h / 1000, SNAP_MM * mm)
        if hit is None:
            return FeatureLocation(None, "read_off_ink")
        points.append(hit)
    parent = list(range(len(points)))

    def root(i: int) -> int:
        while parent[i] != i:
            i = parent[i]
        return i

    for i in range(len(points)):
        for j in range(i + 1, len(points)):
            if math.dist(points[i], points[j]) <= AGREE_MM * mm and _connected(
                flags, w, h, points[i], points[j], LOCAL_MM * mm
            ):
                parent[root(j)] = root(i)
    groups: dict[int, list[tuple[int, int]]] = {}
    for i, p in enumerate(points):
        groups.setdefault(root(i), []).append(p)
    ordered = sorted(groups.values(), key=len, reverse=True)

    def centre(group: list[tuple[int, int]]) -> tuple[int, int]:
        x = sum(p[0] for p in group) / len(group)
        y = sum(p[1] for p in group) / len(group)
        return round(1000 * x / w), round(1000 * y / h)

    if len(ordered) == 1:
        return FeatureLocation(centre(ordered[0]), "agreed_feature", len(points))
    main, rest = ordered[0], [p for g in ordered[1:] for p in g]
    if (
        relation
        and len(ordered) == 2
        and len(main) >= 2
        and len(main) > len(ordered[1])
        and min(math.dist(a, b) for a in main for b in rest) >= APART_MM * mm
    ):
        return FeatureLocation(centre(main), "relation_feature", len(main))
    return FeatureLocation(None, "reads_split_features")


def locate_feature_jpeg(
    raw: bytes, width_mm: float, reads: list[tuple[int, int]], *, relation: bool
) -> FeatureLocation:
    """Use the exact crop bytes the readers saw. The scale comes from the issued box."""
    if width_mm <= 0:
        return FeatureLocation(None, "no_scale")
    with Image.open(io.BytesIO(raw)) as image:
        gray = image.convert("L")
    return locate_feature(gray, gray.width / width_mm, reads, relation=relation)
