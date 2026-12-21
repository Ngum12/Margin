# Pilot guide: question papers from Margin

This guide is for the first pilot. It covers one exam from building the paper to returning
results, and what to write down so the pilot tells us what works, what does not and what to
improve.

## Before the exam

Ready-made pilot papers are in `docs/pilot/`: paste `chemistry.txt`, `economics.txt` or
`mathematics.txt` under "Original and draft scheme" (Question paper), and use
`MARK_SCHEMES.md` for the points.


1. **Students.** Add the class (Classes, or Registers). Every student gets a candidate number
   such as `0147-9`. Print sign-in slips (Student access) or read the numbers out; students
   copy their number into their exercise book. The last digit is a check digit, so most
   copying mistakes are caught.
2. **Questions.** In the exam setup, type the questions or paste them under "Original and
   draft scheme" (choose "Question paper"). Margin splits numbered questions and parts by
   rules first. For each question choose the answer space: lines, a working box, a drawing
   box (check the visual evidence) or none. Add a figure if needed.
3. **Notation.** Use the symbol bar or type: `H_2O`, `x^2`, `SO_4^{2-}`, `{a/b}`,
   `sqrt(x+1)`, `->`, `<=>`, `\deg`, `\Delta`.
4. **Mark scheme.** Enter it, import it, or press "Draft a mark scheme from my questions".
   Check every point. Then mark the exam as ready.
5. **Paper.** Open the paper panel (Sheets tab). Choose:
   - **Photocopy master** (default): print one set, photocopy one per student, plus a few
     continuation sheets.
   - **Named papers**: one printed copy per student, already filled in.
   Check the preview, then press "Issue paper" and print or download the PDF.

## During the exam

- Tell students to write their **candidate number and name on every page**, inside the
  boxes, and to keep writing out of the strip at the foot of the page.
- Long answers go on a continuation sheet, with the number, name and question written on it.
- Collect pages in any order: Margin sorts them by the QR codes.

## After the exam

1. Scan all pages (copier folder or upload a PDF). Orientation and order do not matter.
2. Margin checks the number and its check digit against eligible students on this exam.
   Missing, unclear and reordered names do not block a valid number. A name pointing
   to another registered student is a conflict. A name alone never places a page.
   A manual re-read of a damaged page proposes a student for your confirmation.
3. Open the tray for the rest. Each page shows why it is there and, when possible, a
   suggested student. Check the original against the register, select the correct student
   and confirm the assignment. Leave the page in the tray if identity is uncertain.
   You can type the code printed under a QR to find which exam and page it is.
4. Review the proposed marks and visual evidence. Confirm photocopied scripts yourself.
   For automatic confirmation use [individually issued papers](STACK_PILOT.md).
5. Release results to students when you are ready.

## What to record during the pilot

Write these down per exam; they decide what we change next.

| What | Where to see it |
| :--- | :--- |
| Pages placed automatically versus sent to the tray | Paper panel: "N pages placed by candidate number, M need you" |
| Why pages went to the tray (unreadable number, check digit, name mismatch, ...) | Tray notes |
| Pages placed with the wrong student (should be zero) | Spot-check placed pages |
| Time spent reviewing each script | Results and Queue (active review time) |
| Proposed marks you changed, and by how much | Review and the evaluation report |
| Answers that ran outside their box or onto the strip | Scanned pages |
| Problems with printing, photocopying or scanning | Notes from the exam day |

## Measuring reading quality

After real scripts are marked by teachers, compare the model with them overnight:

```bash
cd backend
uv run python -m app.cli evaluate --data <folder> --backend ollama --report r.json --paper-boxes boxes.json
```

Download `boxes.json` from the paper panel ("Answer box positions"). Run once with and once
without `--paper-boxes` to see whether box reading helps. If it does not, set
`MARGIN_PAPER_BOX_READING=false` in `.env`.
