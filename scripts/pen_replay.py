"""Bundle only the controlled Chemistry test output. Run from the repository root."""

import base64
import csv
import hashlib
import json
import shutil
import sys
from pathlib import Path


def main(source: Path, dest: Path) -> None:
    guide: dict[str, list[str]] = {}
    with Path("practice/Approved-guide.csv").open(encoding="utf-8-sig") as f:
        for row in csv.DictReader(f):
            guide.setdefault(row["question_label"], []).append(row["point_description"])
    papers = {}
    pdfs = dest / "Marked-papers"
    pdfs.mkdir(parents=True, exist_ok=True)
    for letter in "CDEFGH":
        data = json.loads((source / f"{letter}.json").read_text())
        marks: list[object] = []
        for page in data["pages"]:
            digest = hashlib.sha256(base64.b64decode(page["image"], validate=True)).hexdigest()
            if digest != page["sha"] or page["rotation"]:
                raise ValueError("Unexpected test page")
            marks.extend(m for m in page["items"] if "criterion" in m)
        if len(marks) != 20 or len(data["pages"]) != 3:
            raise ValueError("Expected three pages and 20 rubric marks")
        papers[letter] = data
        shutil.copyfile(source / f"Paper-{letter}.pdf", pdfs / f"Paper-{letter}.pdf")
    template = Path(__file__).with_suffix(".html").read_text(encoding="utf-8")
    payload = json.dumps({"papers": papers, "guide": guide}, separators=(",", ":"))
    (dest / "Watch-the-pen.html").write_text(
        template.replace("__PAYLOAD__", payload.replace("<", r"\u003c")), encoding="utf-8"
    )


if __name__ == "__main__":
    main(Path(sys.argv[1]), Path(sys.argv[2]))
