<div align="center">

# Margin

### From handwritten answers to marked papers

Margin helps teachers prepare exams, match scanned pages to students, review evidence and return feedback.
It runs on the school computer in English and French.

[Try the demo](#try-the-demo) · [What's new in v10.2](#margin-v102-the-approved-guide-complete-scripts-and-controlled-spending) · [Windows setup](#get-started-on-windows) · [School pilot](docs/STACK_PILOT.md)

</div>

![Virtual F100C1 replay showing five ticks, a cross for the wrong neutron count and the total on a fictional Chemistry paper](docs/images/virtual.png)

## Why Margin

Teachers in many schools mark large stacks of handwritten scripts by hand, across several
subjects, often with little time for detailed feedback. Marks arrive late, consistency
between markers is hard to check, and students rarely see exactly where they lost a point.

Margin is a school-controlled marking assistant for that work. It runs on a school computer,
keeps scans and records locally, and leaves every decision that matters with the teacher.
It is under active development and has been tested only on synthetic and fictional papers.

**How marking works**

1. **The teacher sets the standard.** The teacher uploads questions and a marking guide, or
   asks the local model for a draft, then edits and approves that exact revision. Nothing is
   marked against a guide the teacher has not approved.
2. **Papers and scans are matched.** Each issued page carries its own QR codes, so scans can
   arrive in any order and are matched to the right student and question. Extra sheets are
   identified by the student's checked candidate number.
3. **Each marking point is decided on its own.** The model proposes a decision for every
   one-mark point, with the evidence it used. Independent readings must agree at 95%
   confidence or more.
4. **Drawings are checked part by part.** For diagrams, maps and graphs, a spatial check
   lists the parts each point needs and whether they are visible.
5. **Uncertain or incomplete work goes to the teacher.** Disagreements, unreadable or hidden
   evidence, low confidence and scripts with missing or unplaced pages are held for review,
   with the reason, while other papers continue. Automatic confirmation happens only under a
   policy the teacher approves for that exam.
6. **Ticks and crosses are placed on the page.** A virtual pen plans each tick or cross
   beside the work it refers to, or in the margin when the place is not certain. The plans
   can be reviewed before anything is drawn.
7. **The teacher returns the work.** Confirmation, return and release to students are
   separate teacher actions.

## Margin v10.2: the approved guide, complete scripts and controlled spending

Margin v10.2 is the cumulative release of v10, v10.1 and v10.2. Every change was verified
offline with automated tests and simulated model replies. **No live model run has been made
on v10, v10.1 or v10.2.** The live results further down come from v9 and v8 and predate
these changes.

### The teacher's approved guide decides every mark (v10, v10.1, v10.2)

- **Explicit approval of one exact revision.** Margin shows the structured rules beside the
  source, and the teacher approves that revision.
  - Uploading, generating, parsing, saving or starting a stack never counts as approval.
  - An approval applies only to the revision the teacher reviewed. An older digest, or
    another exam's guide, approves nothing.
  - Until approval, scans may queue, but grading, confirmation, ink and release are refused.
    The server, the worker, retries, imports and the API all enforce this.
  - Each decision records the guide revision it was made under, and no total mixes revisions.
- **Guide clarifications.** A question about the guide appears once in the exception queue,
  for every affected script.
  - An answer using a method the guide does not cover is never scored by Margin. It waits for
    the teacher's clarification, which becomes a new revision needing fresh approval.
  - Affected scripts are re-marked together. Teacher overrides are kept, and confirmed or
    released scripts are listed for an explicit follow-up.
- **Penalties need the student's own words.** A deduction needs an approved criterion and
  direct evidence from what the student wrote.
  - Quotations of the guide are never mistaken for the student's answer.
  - An arithmetic expression, in symbols or in English or French words, is not a stated value.
- **Notation and units.** Margin holds a point instead of guessing when the reading could
  change the mark: a decimal comma, an exponent, a charge, N·m versus N/m, or a touching or
  crossed-out digit.
  - Inconsistent unit evidence gets one targeted re-read, then a hold.
  - A missing unit costs a mark only when the approved criterion requires the unit.

### Complete scripts, extra sheets and blank backs (v10.1, v10.2)

- **No confirmation while a script is incomplete.** A script with an outstanding page or an
  unplaced scan never confirms automatically. A page that arrives later blocks output until
  a teacher follows it up. Pending evidence is never turned into a zero.
- **The candidate number identifies the student.** A unique, valid candidate number places a
  page. The number has four digits and a check digit, written in the boxes in the header.
  - A name only suggests a student. A name alone never places a page.
  - A number together with another student's clearly different name is a conflict.
  - A bad check digit, or an unknown or unreadable number, never places a page.
- **Continuation sheets.** A continuation sheet with a clear, valid number links itself to the
  student's script, and only the continued question is re-read. If a teacher places the
  sheet, only that question is re-read, and the other decisions are kept. Extra paper never
  earns extra marks.
- **Blank backs.** The back of a single-sided sheet that a sensitive ink check finds empty is
  recorded as a verified blank, and nobody needs to act. A back with writing or faint marks
  is held for the exam's teacher. The original image is always kept, and each decision is
  reversible and audited.

### Virtual pen and comments (v10, v10.1, v10.2)

- **Placement reported plainly.** Every virtual plan counts each deduction once: beside the
  detail, in the margin, beside the answer, held for lack of a safe place, or held for lack
  of a reference.
- **Clearance from the student's writing.** Every planned stroke keeps 1.0 mm from every ink
  pixel of the scanned answer.
- **Continuation sheets carry no ink.** A sign for work continued on an extra sheet goes in
  the margin of the question's main page.
- **Short teacher-style comments.** Modes: Off, Selective or Teacher-only, in English or French.
  - At most one comment per question and per side, two per script, and one automatic hint per
    script. The same wording is never used twice on a script, and silence is allowed.
  - Comments are written only in blank space, with an original single-stroke alphabet.
    Otherwise they go once on a feedback slip.
  - Comment text comes from fixed English and French wording. The model writes none of it.
  - A regrade withdraws or updates the comment and makes the pen plan stale. A plan is
    refused if the teacher's notes or the guide change.

### Controlled spending and truthful labels (v10.1)

- **One budget and ledger for every model path.** Each request is counted and its cost
  reserved before anything is sent.
- **Refusals happen before any connection.** A request is refused for an unknown price, a
  zero or exhausted limit, or an oversized request.
- **No reply is assumed free.** A lost reply or a missing usage report keeps its reservation
  as spent exposure.
- **Each request records its purpose.** Each decision also records its provenance: model,
  version and prompt.
- **Simulated results are always labelled.** The labels appear in the stack, queue, review,
  results and exports. Simulated results can never be printed as a return or released to
  students.
- **The cloud budget starts at zero.** An administrator authorises an amount, pauses or
  resumes in the dashboard. See [GPT-6 Luna marking](#gpt-6-luna-marking).

### Dashboard (v10.2)

- Each paper stack shows one headline state, in English and French with an accessible label:
  1. failure;
  2. teacher action needed;
  3. pen blocked;
  4. waiting for evidence;
  5. processing;
  6. virtual return complete;
  7. grading complete;
  8. empty.

### How v10.2 was verified

| Check | Result |
| --- | --- |
| Full quality gate `python scripts/check.py` (12 steps) | 12 passed, 0 failed |
| Backend tests | 1,151 passed, 0 skipped |
| Frontend tests | 214 passed, in 23 files |
| Browser workflows (Playwright, English and French) | 18 passed |
| Complete workflow from an empty folder: set-up, spending authorisation, guide, papers, scans, marking, review, virtual pen and exports | Passed with simulated model replies |
| Spending faults: limit reached mid-question, pause, restart, lost reply, refused key and simultaneous workers | No overspending, no reply bought twice, no answer turned into zero |
| Fault-tolerance queue: 104 virtual scripts with delayed scans, a worker restart, outages, duplicate jobs, lost acknowledgements and concurrent re-grades | One decision per criterion, every run on the approved revision, no unknown turned into zero, nothing left queued |
| Live model run | **Not made.** No accuracy figure in this section comes from a live model. |

During development, simulated evaluations ran end to end on synthetic two-sided scripts in
six subjects. They exercise the software path: identity, holds, placement, comments and
spending. They do not measure how accurately a real model marks.

## Earlier releases and their live results

### Margin v9: reason about diagram parts and keep pen plans current

Margin v9 builds on v8. Each grading decision is still made first, separately from where the
virtual pen draws it.

- **Diagram parts.** For drawings, maps and graphs, the spatial check lists each part a
  marking point needs. It reports whether the part is visible, partly hidden or hidden, and
  whether it meets the requirement.
  - A hidden part that the point needs holds the point.
  - A hidden part that the point does not need no longer holds an independent visible feature.
  - Parts never override the 95% agreement rule or a disagreement between readings.
- **A reason for every hold.** Each held point shows one cause:
  - illegible handwriting;
  - obscured evidence;
  - contradictory decisions;
  - ambiguous geometry;
  - missing information;
  - low confidence;
  - a cropping problem;
  - an incomplete model reply.

  The review card and the dashboard show it in English and French.
- **Tighter sign placement.** A cross goes beside a phrase only when the agreed words match
  what the readings quoted. A drawing detail must touch ink, the readings must agree within
  3 mm and the detail must be joined by ink. Otherwise the sign goes to the margin, and the
  review screen says why.
- **Pen plans that cannot go stale.** Each virtual pen plan records the page registration,
  its coordinate frame, every criterion's sign and reason, and the signs it withheld. If the
  sheet, the teacher's review or the planner changes, the plan is refused before anything is
  drawn.
- **Scripts and points counted apart.** The stack dashboard shows scripts received,
  processing, in review, ready to return, returned and recoverable, separately from marking
  points.

#### Results on a synthetic duplex benchmark (v9 live model run, virtual pen)

The maintainer ran GPT-6 Luna once on a frozen v9 build.
- **The benchmark:** 18 synthetic two-sided scripts in six subjects, with 36 faces,
  72 questions and 216 one-mark criteria. Six criteria were deliberately hidden.
- **The answers** were synthetic, not students' handwriting, and strokes were planned on the
  virtual page only.
- **The scripts, keys and raw results** are kept outside this repository.

| Measure | v9 live run |
| --- | ---: |
| Automatic decisions on clear criteria matching the proposed key | 205 of 206 |
| Clear criteria decided automatically | 206 of 210 |
| Clear criteria held for a teacher | 4 |
| Wrong automatic decisions | 1 (a correct answer marked down) |
| Deliberately hidden criteria held for a teacher | 6 of 6 |
| Clear diagram criteria matching the key | 43 of 43 |
| Scripts with a complete total | 10 of 18 (9 of the 10 matched exactly) |
| Crosses within 5 mm of the error, deductions with a reference area | 37 of 54 |
| Crosses within 5 mm of the error, all planned crosses | 37 of 66 |
| Model requests and time | 172 requests in 210.5 s |
| Estimated model cost | USD 0.104 for the batch, about USD 0.006 per script |

- **The limits of this sample:** it is small and synthetic, it was marked by one model
  family, and it used the prices entered for the run.
- **It is no longer an unseen test.** The benchmark has been used, so it cannot test later
  versions fairly.
- **These results do not show that Margin is ready for school use.**
- **Not comparable with v8.** The v8 figures below come from a different set of papers.

### Margin v8: decide the mark, then place the pen

Margin v8 keeps each grading decision separate from where the virtual pen draws it. A sign
goes beside the student's work only when independent readings agree on the place. Otherwise
it goes in the margin, and the review screen says why. Moving a sign never changes a mark.

- **Word and phrase location.** Margin splits the handwriting in each answer crop into lines
  and words. A cross goes beside a word or a short quoted phrase only when:
  - two readings point to the same one;
  - the crop still matches the scan;
  - there is clear space.

  Readings that point to different words, a changed crop or a crowded line send the sign to
  the margin.
- **Placement reasons.** Every tick and cross records why it is where it is. It may be beside
  an agreed word, phrase or diagram detail. Or it may be in the margin, because the readings
  disagreed, no location was given, the crop changed or there was no clear space.
- **Drawings and maps.** Drawing questions and questions with a figure need a third, spatial
  check before automatic confirmation.
- **Versioned pen plans and safer restore.** Plans made by an earlier planner are replaced,
  not replayed. Restore checks every name in a backup exactly as stored before any data is
  replaced.

#### Results on synthetic practice papers (v8 live model run)

On 22 December 2026 the owner ran GPT-6 Luna once on 15 synthetic practice papers in Biology,
Geography, Mathematics, Physics and English Language: 45 questions and 135 marking points.
The papers, guides, scoring keys and raw results are kept outside this repository.

| Measure | v8 live run |
| --- | ---: |
| Clear points marked automatically, all correct | 127 of 130 |
| Clear points held for a teacher | 3 |
| Wrong automatic decisions | 0 |
| Deliberately hidden details held for a teacher | 5 of 5 |
| Papers fully marked without review | 9 of 15 |
| Clear diagram points resolved | 29 of 32 |
| Crosses within 5 mm of the error, all deductions | 25 of 38 |
| Crosses within 5 mm, deductions with a reference area | 25 of 32 |
| Model requests and time | 112 requests in 63 s |
| Estimated model cost | USD 0.055, about USD 0.37 per 100 short papers |

- **The cost** uses the prices entered for the run: USD 0.10 per million input tokens and
  USD 0.50 per million output tokens.
- **The distances** are measured on the virtual A4 page against approximate reference areas.
  They are not physical pen accuracy.
- **Not an unseen test.** The same papers were used during development.

![Controlled replay of paper D showing two ticks, an error beside the receiver and a margin cross](docs/images/pen-diagram.png)

[Read the results and limits of the controlled pen test](TEST-REPORT.md).

## GPT-6 Luna marking

[Set up Luna or switch models](docs/LUNA.md) for issued Margin papers. Luna sees the answer
crops, the question, the rubric and any optional figure. By default the school reader
handles identity and transcription.

Cloud marking is off until an administrator turns it on:

1. **Configure the server.** Add the API key and the model's current prices to `.env`, then
   restart Margin. The key is never entered or shown in the browser.
2. **Authorise an amount** in **Settings → AI Model & Spending**. It starts at USD 0.00.
   Raising it needs an explicit confirmation, and every change is audited.
3. **Check access** (no charge), then mark. The same page shows the estimated spending and what
   remains, and it can pause cloud marking at any time.

Margin reserves the cost of each request before sending it. When the amount runs out, work
waits without losing answers or turning them into zeros, and continues once more is
authorised. **Set a spending limit in the provider account as well.** Margin's local
accounting is not a billing ceiling. These controls were tested with simulated replies. No
live request has been made since v9.

On a configured school computer with Ollama running, the launcher selects the marker for one
launch:

```powershell
python scripts/run.py --marker ollama        # local marking
python scripts/run.py --marker gpt-6-luna    # cloud marking, within the authorised amount
```

A model change pauses previous automatic confirmation policies until the teacher approves the
new setup.

## Try the demo

Open **Try the paper demo** at sign-in or on the teacher dashboard. On a running local
installation you can also visit [the demo](http://127.0.0.1:8000/demo). In the demo you can:
- walk through a class register;
- approve the sample guide;
- see why one scan is held;
- watch the other paper receive five ticks, one cross and a circled total;
- replay the pen, or switch between English and French. The sample paper itself is in English.

To make a **standalone presentation** with Node.js and npm, run from this checkout.

```powershell
Set-Location frontend
npm ci
npm run demo
Start-Process .\offline\Margin-Demo.html
```

Copy that one HTML file to the presentation computer and open it in Edge or Chrome.
- **What it contains:** fictional data, preset decisions and pen paths from the virtual
  planner.
- **What it needs:** nothing else. It runs offline without an account, Python, model,
  database or printer.
- **When to use it:** when presenting on a shared screen, so a signed-in teacher session is
  not exposed.

## Built around the school day

1. **Prepare the exam.** Import a class, create or upload questions, and check the marking
   points. A teacher can request a local draft and edit it before approving it.
2. **Issue papers.** Use individually issued sheets for automatic confirmation.
   - For a photocopied master, give out the permanent candidate numbers.
   - Every printed side has its own page identity.
   - Students write their candidate number on any continuation sheet.
3. **Collect answers.** Upload a PDF, photograph pages or configure a school scan folder.
   - Margin checks the page codes and the register.
   - A checked number identifies the student even if their name is missing or reversed.
   - Conflicting identities stay in the tray.
4. **Mark and review.** Teacher review is the default.
   - An approved live exam can opt into automatic confirmation for eligible, complete scripts.
   - The worker holds uncertain work, including unverified whole-question zeros, and continues
     with the rest.
   - Teacher-only criteria stay with the teacher.
5. **Return work.** Confirmed results support marked PDFs, feedback slips and configured IPP
   printing. Releasing marks to students remains a separate teacher action.

| Mode | What you can show | What it needs |
| --- | --- | --- |
| Offline demo or `/demo` | A fictional Chemistry example with animated marks | A browser and the file or running site |
| Signed-in practice | Real dashboard, fictional classes, uploads and teacher review | Local app, worker and a separate mock database |
| Live marking | Proposals on issued answer boxes | Approved guide, Ollama and the local model. Optional: cloud marking with your own API key and an authorised amount |
| Virtual F100C1 | Stroke plans for eligible confirmed papers on their scanned pages | Live workflow and issued named papers. No printer required |
| School printer | New copies or slips | Configured PDF-capable IPP printer |

**Machine status.** The F100C1 is a software simulator. It cannot feed, flip or ink an
original. The [device integration notes](docs/F100C1.md) set out the current boundary and the
checks needed before connecting a physical prototype.

## Inside Margin

### A workspace that shows what needs attention

The station shows:
- the last worker heartbeat;
- model availability;
- scan intake;
- the configured printer.

Each paper stack shows one headline state. Open an active virtual queue to follow a script;
its counts track confirmed scripts waiting for a plan, drawn successfully or held for review.
Printer configuration alone does not show that a printer is reachable.

![Teacher dashboard with virtual station, model and worker status, registers and exam queues](docs/images/dashboard.png)

### The answer and the reasoning, side by side

The marking desk keeps the original page beside the mark-scheme checklist. Evidence, proposed
marks and teacher decisions stay visible together, with keyboard shortcuts for review. Visual
questions can use image evidence. Teacher-only items require a human mark.

![Margin marking desk showing a synthetic script beside its evidence and marking checklist](docs/images/marking-desk.png)

### A private way to return results

Teachers issue student codes and one-time PINs from **Student sign-in slips**.
- Students choose their own PIN at first sign-in.
- They see only their released work: original pages, marks, permitted feedback and progress.
- Remark requests are made per question, so the discussion stays attached to the answer.

<details>
<summary><strong>See the student sign-in slip controls</strong></summary>

![Student sign-in slip controls with a fictional class register and individual issue buttons](docs/images/student-access.png)

</details>

*These are captures of the running application with fictional school data and mock AI.
Mock-model notices are intentionally visible. The screenshots demonstrate the workflow, not
handwriting-recognition accuracy.*

## What schools can do

| Area | Included |
| :--- | :--- |
| **Class registers** | Confirmed XLSX, CSV, pasted-text and local photo/PDF imports; persistent student records, register order and history. |
| **Mark schemes** | Local PDF, DOCX, image, text and CSV imports; editable drafts; approved revisions and clarifications; school library; alternatives, rejects, any-N groups, M/A dependencies and ecf. |
| **Paper workflow** | Per-page QR answer sheets, spares, continuation sheets, cover sheets and A4 labels; watched scan inbox, mixed-exam routing, blank-back checks and an attention list. |
| **Marking & review** | Automatic eligible-script marking, restart checkpoints, confidence ordering, teacher-only items and audited confirmation/reopening. |
| **Returning work** | Direct IPP printing, feedback slips or full marked reprints, class/selected/unprinted batches and a durable print queue. |
| **Results & students** | Question averages, zero-score shares, Excel export, release controls, private student access, remarks and optional department-head escalation. |

### Subjects and pilot checks

The Cameroon GCE Ordinary Level configuration includes:
- Biology, Chemistry, Physics and Mathematics;
- Computer Science and Economics;
- English Language, Literature in English and French;
- Geography and History.

These profiles supply bilingual labels and transcription hints. Schools should check each
subject and paper type against independently marked examples before relying on model
suggestions.

See [the teacher workflow and pilot checklist](docs/TEACHER_PILOT.md) for the print recovery
procedure, upgrade precautions and checks to run on school equipment.

## Your school keeps control

- **Local by default.** The school stores the database and original scans, and all assets are
  bundled locally. Choosing OpenAI would send cropped work and marking criteria outside the
  school.
- **Teachers decide.** An automatic policy needs explicit per-exam approval of the exact guide
  revision. Confirmation and student release are separate actions.
- **Spending is controlled.** Every model request passes one shared budget. The cloud limit
  starts at zero, only an administrator can raise it, and an unknown price refuses the request.
- **Access is scoped.** Administrators, department heads, teachers and students have
  server-enforced permissions. Students see their own released records.
- **Recovery is planned.** Persistent jobs resume after interruption. Local backups include
  database snapshots and checksummed files. Restore validates the archive before replacing
  data, and keeps the previous directory.
- **Learning is opt-in.** Training exports require school and individual consent.
  - They contain aggregate correction statistics and suppress small groups.
  - They exclude handwriting, names, identifiers and free text.
  - Nothing is sent automatically.

Optional **student access from home** serves the signed-in student's released work over
HTTPS from the school box.
- **It needs** school internet, DNS and a reachable public address.
- **It does not expose** staff screens, the model, SMB or printer ports, which remain private.

[Configure home access →](docs/WINDOWS_SCHOOL_SETUP.md#optional-student-access-from-home)

## Development status

| Area | Status |
| --- | --- |
| Registers, questions, marking guides, QR answer sheets and scan intake | Implemented and covered by automated tests |
| Teacher approval of guides, review, confirmation, return and student release | Implemented |
| Approved guide revisions, clarifications and follow-up (v10–v10.2) | Implemented and covered by offline tests |
| Evidence, notation and unit rules (v10, v10.1) | Implemented offline. Not measured on a live run |
| Complete-script checks, candidate-number identification, continuation sheets and blank backs (v10.1, v10.2) | Implemented offline. Recognition of handwritten numbers not measured on a live run |
| Shared request budget, ledger and provenance labels (v10.1) | Implemented and covered by offline tests |
| Cloud marking controls: spending authorisation, pause and connection test (v10.2) | Implemented. Tested with simulated replies, not with a live provider |
| Selective comments (v10, v10.2) | Implemented offline. Usefulness not reviewed by teachers |
| Per-point AI marking with independent readings and teacher holds | Implemented. Accuracy measured on synthetic papers only (v8, v9) |
| Diagram part reasoning (v9) | Experimental. One synthetic benchmark |
| Tick and cross placement beside the work | Experimental. Virtual page only, with a margin fallback |
| Virtual F100C1: stroke plans, stale-plan refusal and replay | Implemented as a software simulator |
| Physical F100C1 pen, feeding and flipping original papers, calibration | Planned. Not built or demonstrated |
| Use with real students' handwriting in a school | Not validated. Pilot checks are required first |

## Current limitations

- **No live run of v10, v10.1 or v10.2.** The newest live measurements are from v9, before
  the changes in this release.
- **Real handwriting is untested.** All automated tests and the v8 and v9 live runs use
  synthetic papers. Accuracy on students' own handwriting has not been measured.
- **Automatic marking can be wrong.** In the v9 benchmark, one clear criterion was marked
  down although the answer was correct. Only confirmation policies that the school approves
  may confirm a decision automatically.
- **Crosses often miss the exact place.** In the v9 benchmark, 37 of 66 planned crosses landed
  within 5 mm of the error. The others went to the margin or landed further away.
- **Teacher review remains.** In the v9 benchmark, four clear criteria were held in addition
  to the six hidden ones, and 8 of 18 scripts had no complete total without a teacher.
- **Identity relies on the candidate number.** A name only suggests a student, and names that
  differ by a character or two cannot be told apart. A wrong but valid number written on an
  extra sheet can therefore point to another student unless the names clearly differ.
- **Continuation sheets carry no ink.** Signs for continued work go in the margin of the main
  page.
- **Confidence is an estimate.** The model reports its own confidence. Readings from the same
  model can share a mistake.
- **Cloud marking leaves the school and costs money.** GPT-6 Luna receives cropped answers and
  the marking guide. It needs internet, an OpenAI project key and billing. Margin's spending
  figures are estimates, and its limit is not a provider billing ceiling.
- **The F100C1 is a simulator.** It plans strokes on scanned pages. No physical pen, feeder or
  printer is driven, and nothing has been calibrated on hardware.

## Get started on Windows

**Prerequisites:** Git, Python 3.12, uv and Node.js/npm. Start with a dedicated Windows
account, a local SSD and approximately 16 GB RAM. Real marking also needs Ollama and the local
model; GPU capacity affects marking speed.

Open PowerShell and prepare the application:

```powershell
git clone https://github.com/Ngum12/Margin.git
Set-Location Margin
Copy-Item .env.example .env
$env:UV_PYTHON_PREFERENCE = "only-managed"
uv python install 3.12
Set-Location backend
uv sync --frozen
Set-Location ..\frontend
npm ci
npm run build
Set-Location ..
```

For a fresh signed-in practice installation, open the settings with `notepad .env` and set `MARGIN_ENV=development` and
`MARGIN_AI_BACKEND=mock` in `.env`. Then create the school and administrator:

```powershell
Set-Location backend
uv run python -m app.cli migrate
uv run python -m app.cli init-school --name "Your School" --country Cameroon
uv run python -m app.cli create-user --username admin --display-name "Administrator" --role admin
Set-Location ..
python scripts/run.py
```

- **Passwords** are prompted privately.
- **Keep the launcher running:** it starts both the web app and the worker.
- **For this local demo,** open `http://127.0.0.1:8000` on the same computer.
- **Run one launcher per school database.**

### Your first examination

1. **Settings → Staff accounts:** add a teacher. Then create a class and add its students.
2. **As the teacher, create an exam** and import a guide, type one, or ask the local model for
   a draft. Check it and choose **Approve this guide**.
3. **Print the question paper.** Use one named copy per student for automatic marking.
4. **Upload the scans** and check the page orientation.
5. **Start marking.** Review the answers held for you, then confirm each script.
6. **Follow the virtual pen**, then download the results and the marked papers.

In mock mode the marks are made up and labelled "Test model". Real marking needs
`MARGIN_AI_BACKEND=ollama` with the local model, or [cloud marking](docs/LUNA.md). The virtual
F100C1 also needs one of these. It is a simulator and moves no hardware.

### If something goes wrong

| Problem | What to check |
| --- | --- |
| `uv`, `npm` or `git` is not recognised | Install it, then open a new PowerShell window |
| Port 8000 is in use | Close the other Margin window, or change `MARGIN_PORT` in `.env` |
| The dashboard says the background worker is not running | Keep the launcher window open. It runs the web app and the worker |
| The model is unavailable | Start Ollama and run `ollama pull qwen3-vl:4b-instruct` |
| Cloud marking waits | Open **Settings → AI Model & Spending**. It states the reason |
| Margin refuses to start | Read the last line in PowerShell. It names the setting to correct |

**Next:** follow the [Windows quick start](docs/WINDOWS_QUICKSTART.md) to configure real local
AI, HTTPS, the copier and printer, student access and nightly backups. Production uses
`MARGIN_ENV=production` and `MARGIN_AI_BACKEND=ollama`. Secure HTTPS setup is required
before school-network sign-in.

<details>
<summary><strong>Try the three-subject demonstration</strong></summary>

With the school created and mock mode selected, run once from `backend`:

```powershell
uv run python -m app.cli seed-demo
```

Choose a password for the `demo` teacher. Margin creates six fictional students and ready
Chemistry, Mathematics and Economics exams. Mock output is labelled and does not measure real
marking accuracy.

</details>

<details>
<summary><strong>Update an existing installation</strong></summary>

1. Verify a backup.
2. Stop the launcher and the worker.
3. Check that the current branch tracks the approved release and that the working tree is
   clean.
4. Run from the repository root:

```powershell
git pull --ff-only
Set-Location backend
uv sync --frozen
Set-Location ..\frontend
npm ci
Set-Location ..
python scripts/run.py --rebuild
```

5. Refresh the browser with **Ctrl+Shift+R**.

Rebuilding matters: pulling the source alone does not replace the frontend already being
served. Startup applies the database migrations, including the two added in v10 and v10.1 for
guide revisions, continuations, the budget and provenance.

</details>

## Documentation

| Guide | What you will find |
| :--- | :--- |
| [Windows quick start](docs/WINDOWS_QUICKSTART.md) | Installation commands, teacher workflow, student access and backup essentials. |
| [School hardware & home access](docs/WINDOWS_SCHOOL_SETUP.md) | Native Windows SMB, copier setup, IPP printing and optional public student HTTPS. |
| [Installation & recovery](docs/INSTALL.md) | HTTPS, Docker alternative, startup, upgrades and a restore checklist. |
| [Paper stack](docs/STACK_PILOT.md) · [Virtual pen](docs/F100C1.md) | Automation, holds, model settings and the prototype boundary. |
| [GPT-6 Luna](docs/LUNA.md) | Cloud marking settings, verification policy and the v10.2 budget lock. |
| [Pilot guide](docs/PILOT_GUIDE.md) | Building a question paper, candidate numbers, scanning, the tray and what to record. |
| [Blueprint implementation audit](docs/BLUEPRINT_AUDIT.md) | Delivered stages, format limitations and school acceptance checks. |
| [Architecture & development rules](CLAUDE.md) | Application structure, permissions, review rules and engineering conventions. |
| [Technical decisions](docs/DECISIONS.md) | Design decisions and investigated failures. |
| [Dependencies](docs/DEPENDENCIES.md) · [Third-party notices](THIRD_PARTY_NOTICES.md) | Approved versions and dependency licences. |

## Development & verification

FastAPI · React / TypeScript · SQLite · Ollama · Windows SMB · IPP

Run the complete check suite from the repository root:

```powershell
python scripts/check.py
```

**What it checks:**
- **backend:** Python formatting, lint, types, tests and dependency notices;
- **frontend:** formatting, lint, types, tests, the production and offline builds, and
  real-browser workflows.

**Browser checks** use installed Edge; `MARGIN_BROWSER_PATH` can select another installed
Chromium browser. No real student data is needed for the tests.

**Before a school pilot,** verify these on the school's own equipment:
- copier feeding and QR legibility;
- Windows sharing;
- printer PDF, duplex and status support;
- phone-camera quality;
- backup restore.

Public home access also needs DNS, TLS and router checks. The mock test suite does not show
real handwriting accuracy.

**File format limits:**
- Legacy `.doc` and `.xls` files need converting to supported formats.
- Embedded DOCX images must be supplied as PDF or images for OCR.
- Strongly distorted or blurred phone photos need retaking.
- Experimental marks-only overprinting onto originals remains deferred.
