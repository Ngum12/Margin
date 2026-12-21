<div align="center">

# Margin

### From handwritten answers to marked papers

Margin helps teachers prepare exams, match scanned pages to students, review evidence and return feedback.
It runs on the school computer in English and French.

[Try the demo](#try-the-demo) · [Teacher dashboard](#inside-margin) · [Windows setup](#get-started-on-windows) · [School pilot](docs/STACK_PILOT.md)

</div>

![Virtual F100C1 replay showing five ticks, a cross for the wrong neutron count and the total on a fictional Chemistry paper](docs/images/virtual.png)

## See the pen follow a marking point

![Controlled replay of paper D showing two ticks, an error beside the receiver and a margin cross](docs/images/pen-diagram.png)

In the practice ZIP, open **Watch-the-pen.html** for an offline replay. Choose paper D,
then **Jump to diagram**. Watch the mark for the delivery tube and the separate cross by
the upright receiver. Select any of the 20 points to see its approved criterion. The six
PDFs and replay use controlled test inputs. [Read the results and limits](TEST-REPORT.md).

On newly marked named papers, Luna reports the location of supporting handwriting,
calculations and drawing features in each answer crop. Margin checks agreement between
reads, verifies the crop against the scan and looks for space beside the detail. Each
one-mark criterion gets its own decision. When no safe target exists, the mark belongs
in the margin or the virtual plan is held. A missing answer has no invented location.

**For the previous six-paper pilot**, close the old server and run
`Locate-Existing.cmd` in a fresh extraction before opening the new dashboard. This
copies the old practice data, then requests explicit consent for a paid location pass.
It preserves the teacher's grades. [Follow the Windows guide](START-HERE.txt).

## Luna in the teacher dashboard

For the prebuilt ZIP, read [START-HERE.txt](START-HERE.txt). Extract to a new folder,
run `Start-Margin.cmd` and sign in as `teacher` with the password you choose. It starts the
real dashboard and worker on a separate practice database at http://127.0.0.1:8016. The
launcher generates an 18-page named stack from the six synthetic Chemistry papers and the
approved 20-point guide. No live marks or credentials are bundled. From a source checkout,
build the frontend first with `npm ci` and `npm run build` inside `frontend/`.

In **Scans → Paper stack**, approve automatic marking for the exam before upload. Up to four
questions from one script can run concurrently. Two reads check the original pixels. Selected
answers get a third check. Open **Points to review** for disagreements and unreadable answers.
The teacher can change carried marks. Missing scans, unsafe crops, dependent scores or provider
failures may require more review. Results stay private until release.

## GPT-6 Luna marking

[Set up Luna or switch models](docs/LUNA.md) for issued Margin papers. On a configured
school computer with Ollama running, use this command to make Luna the primary marker for
one launch. The terminal asks privately for the OpenAI project key if needed.

```powershell
python scripts/run.py --marker gpt-6-luna --rebuild
```

This enables external processing for all eligible jobs, including pending work. Use approved
practice materials first. By default the school reader handles identity and transcription. Luna sees
the answer crops, question, rubric and optional figure. The dashboard reports model access
and any shutdown date the provider supplies. Stop the launcher and run
`python scripts/run.py --marker ollama` for local marking. A model change pauses previous
automatic confirmation policies until the teacher approves the new setup.

## Try the demo

Open **Try the paper demo** at sign-in or on the teacher dashboard. On a running local
installation you can also visit [the demo](http://127.0.0.1:8000/demo).
Walk through a class register, approve the sample guide, see why one scan is held and
watch the other paper receive five ticks, one cross and a circled total. Replay the
pen or switch between English and French. The sample paper itself is in English.

To make a **standalone presentation** with Node.js and npm, run from this checkout.

```powershell
Set-Location frontend
npm ci
npm run demo
Start-Process .\offline\Margin-Demo.html
```

Copy that one HTML file to the presentation computer and open it in Edge or Chrome.
It contains fictional data, preset decisions and pen paths from the virtual planner.
It runs offline without an account, Python, model, database or printer. Use this file
when presenting on a shared screen to avoid exposing a signed-in teacher session.

## Built around the school day

1. **Prepare the exam.** Import a class, create or upload questions, and check the marking points. A teacher can request a local draft and edit it before approval.
2. **Issue papers.** Use individually issued sheets for automatic confirmation. For a photocopied master, distribute the permanent candidate numbers. Give every printed side its own page identity.
3. **Collect answers.** Upload a PDF, photograph pages or configure a school scan folder. Margin checks the page codes and register. A checked number on a shared sheet can match an eligible student even if their name is missing or reversed. Conflicting identities stay in the tray.
4. **Mark and review.** Teacher review is the default. An approved live exam can opt into automatic confirmation for eligible scripts. The worker holds uncertain work, including unverified whole-question zeros, and continues with the rest. Teacher-only criteria stay with the teacher.
5. **Return work.** Confirmed results support marked PDFs, feedback slips and configured IPP printing. Releasing marks to students remains a separate teacher action.

| Mode | What you can show | What it needs |
| --- | --- | --- |
| Offline demo or `/demo` | A fictional Chemistry example with animated marks | A browser and the file or running site |
| Signed-in practice | Real dashboard, fictional classes, uploads and teacher review | Local app, worker and a separate mock database |
| Live marking | Local proposals or GPT-6 Luna on issued answer boxes | Approved guide and tested marker. The local reader is optional for direct named-paper checks. Luna requires internet and an API key |
| Virtual F100C1 | Stroke plans for eligible confirmed papers on their scanned pages | Live workflow and issued named papers. No printer required |
| School printer | New copies or slips | Configured PDF-capable IPP printer |

**Machine status.** The F100C1 is a software simulator. It cannot feed, flip or ink an original.
The [device integration notes](docs/F100C1.md) define the current boundary and the checks
needed before connecting a physical prototype.

## Inside Margin

### A workspace that shows what needs attention

The station shows the last worker heartbeat status, model availability, scan intake
and configured printer. Open an active virtual queue to follow a script. The counts
track confirmed scripts waiting for a plan, drawn successfully or held for review.
Printer configuration alone does not establish that a printer is reachable.

![Teacher dashboard with virtual station, model and worker status, registers and exam queues](docs/images/dashboard.png)

### The answer and the reasoning, side by side

The marking desk keeps the original page beside the mark-scheme checklist.
Evidence, proposed marks and teacher decisions stay visible together, with keyboard
shortcuts for review. Visual questions can use image evidence. Teacher-only items require a human mark.

![Margin marking desk showing a synthetic script beside its evidence and marking checklist](docs/images/marking-desk.png)

### A private way to return results

Teachers issue student codes and one-time PINs from **Student sign-in slips**.
Students choose their own PIN at first sign-in and see only their released work:
original pages, marks, permitted feedback and progress. Question-level remark
requests keep the discussion attached to the answer.

<details>
<summary><strong>See the student sign-in slip controls</strong></summary>

![Student sign-in slip controls with a fictional class register and individual issue buttons](docs/images/student-access.png)

</details>

*These are captures of the running application with fictional school data and mock
AI. Mock-model notices are intentionally visible; the screenshots demonstrate the
workflow, not handwriting-recognition accuracy.*

## What schools can do

| Area | Included |
| :--- | :--- |
| **Class registers** | Confirmed XLSX, CSV, pasted-text and local photo/PDF imports; persistent student records, register order and history. |
| **Mark schemes** | Local PDF, DOCX, image, text and CSV imports; editable drafts; school library; alternatives, rejects, any-N groups, M/A dependencies and ecf. |
| **Paper workflow** | Per-page QR answer sheets, spares, cover sheets and A4 labels; watched scan inbox, mixed-exam routing and an attention list. |
| **Marking & review** | Automatic eligible-script marking, restart checkpoints, confidence ordering, teacher-only items and audited confirmation/reopening. |
| **Returning work** | Direct IPP printing, feedback slips or full marked reprints, class/selected/unprinted batches and a durable print queue. |
| **Results & students** | Question averages, zero-score shares, Excel export, release controls, private student access, remarks and optional department-head escalation. |

### Subjects and pilot checks

The Cameroon GCE Ordinary Level configuration includes Biology, Chemistry,
Computer Science, Economics, English Language, French, Geography, History,
Literature in English, Mathematics and Physics. These profiles supply bilingual
labels and transcription hints. Schools should check each subject and paper type
against independently marked examples before relying on model suggestions.

See [the teacher workflow and pilot checklist](docs/TEACHER_PILOT.md) for the
print recovery procedure, upgrade precautions and checks to run on school equipment.

## Your school keeps control

- **Local by default.** The school stores the database and original scans. Choosing OpenAI
  sends cropped work and marking criteria outside the school. Assets are bundled locally.
- **Teachers decide.** An automatic policy needs explicit per-exam approval.
  Confirmation and student release are separate actions.
- **Access is scoped.** Administrators, department heads, teachers and students
  have server-enforced permissions. Students see their own released records.
- **Recovery is planned.** Persistent jobs resume after interruption. Local
  backups include database snapshots and checksummed files; restore validates
  the archive before replacing data and keeps the previous directory.
- **Learning is opt-in.** Training exports require school and individual consent.
  They contain aggregate correction statistics, suppress small groups, and exclude
  handwriting, names, identifiers and free text. Nothing is sent automatically.

Optional **student access from home** serves the signed-in student's released work
over HTTPS from the school box. It needs school internet, DNS and a reachable public
address. Staff screens, the model, SMB and printer ports remain private.
[Configure home access →](docs/WINDOWS_SCHOOL_SETUP.md#optional-student-access-from-home)

## Get started on Windows

**Prerequisites:** Git, Python 3.12, uv and Node.js/npm. Start with a dedicated
Windows account, a local SSD and approximately 16 GB RAM. Real marking also needs
Ollama and the local model; GPU capacity affects marking speed.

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

For a fresh signed-in practice installation, set `MARGIN_ENV=development` and
`MARGIN_AI_BACKEND=mock` in `.env`. Then create the school and administrator:

```powershell
Set-Location backend
uv run python -m app.cli migrate
uv run python -m app.cli init-school --name "Your School" --country Cameroon
uv run python -m app.cli create-user --username admin --display-name "Administrator" --role admin
Set-Location ..
python scripts/run.py
```

Passwords are prompted privately. Keep the launcher running: it starts both the
web app and worker. For this local demo, open `http://127.0.0.1:8000` on the same
computer. Run one launcher per school database.

**Next:** follow the [Windows quick start](docs/WINDOWS_QUICKSTART.md) to configure
real local AI, HTTPS, the copier and printer, student access and nightly backups.
Production uses `MARGIN_ENV=production` and `MARGIN_AI_BACKEND=ollama`; secure
HTTPS setup is required before school-network sign-in.

<details>
<summary><strong>Try the three-subject demonstration</strong></summary>

With the school created and mock mode selected, run once from `backend`:

```powershell
uv run python -m app.cli seed-demo
```

Choose a password for the `demo` teacher. Margin creates six fictional students
and ready Chemistry, Mathematics and Economics exams. Mock output is labelled
and does not measure real marking accuracy.

</details>

<details>
<summary><strong>Update an existing installation</strong></summary>

Verify a backup and stop the launcher and worker. Check that the current branch tracks the approved release and the working tree is clean. Then run from the repository root.

```powershell
git pull --ff-only
Set-Location backend
uv sync --frozen
Set-Location ..\frontend
npm ci
Set-Location ..
python scripts/run.py --rebuild
```

Refresh the browser with **Ctrl+Shift+R**. Rebuilding matters: pulling source alone
does not replace the frontend already being served. Startup applies migrations.

</details>

## Documentation

| Guide | What you will find |
| :--- | :--- |
| [Windows quick start](docs/WINDOWS_QUICKSTART.md) | Installation commands, teacher workflow, student access and backup essentials. |
| [School hardware & home access](docs/WINDOWS_SCHOOL_SETUP.md) | Native Windows SMB, copier setup, IPP printing and optional public student HTTPS. |
| [Installation & recovery](docs/INSTALL.md) | HTTPS, Docker alternative, startup, upgrades and a restore checklist. |
| [Paper stack](docs/STACK_PILOT.md) · [Virtual pen](docs/F100C1.md) | Automation, holds, model settings and the prototype boundary. |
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

It checks Python formatting, lint, types, tests and dependency notices. It also checks frontend
formatting, lint, types, tests, production and offline builds, and real-browser workflows.
Browser checks use installed Edge; `MARGIN_BROWSER_PATH` can select another
installed Chromium browser. No real student data is needed for the tests.

**Before a school pilot:** verify copier feeding/QR legibility, Windows sharing,
printer PDF/duplex/status support, phone-camera quality and backup restore on the
school's equipment. Public home access also needs DNS/TLS/router verification.
Real handwriting accuracy has not been established by the mock test suite.

Legacy `.doc`/`.xls` files need conversion to supported formats. Embedded DOCX
images must be supplied as PDF or images for OCR. Strongly distorted or blurred
phone photos need retaking. Experimental marks-only overprinting onto originals
remains deferred.
