from dataclasses import replace

from app.ai.types import PointProposal
from app.db.models import ErrorCategory
from app.services import verification


def test_disputed_error_location_does_not_undermine_a_clear_grade() -> None:
    first = PointProposal(
        1, 0, "wrong digit", 0.99, ErrorCategory.CONCEPTUAL_ERROR, target=(1, 201, 300)
    )
    for x, y, local in [(211, 318, True), (212, 300, False), (201, 319, False)]:
        second = replace(first, target=(1, x, y))
        (p,) = verification.verify((first,), (second,), lambda: (first,))
        assert p.awarded_marks == 0
        assert p.verification
        assert p.verification["status"] == "verified"
        assert ("anchor" in p.verification) is local
