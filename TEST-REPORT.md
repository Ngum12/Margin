# Margin dashboard verification report

21 December 2026 · Local build based on `feature/luna-marking` at `d088b2f`

## What the teacher sees

These screenshots show the real dashboard with **simulated model responses**. The scores were deliberately chosen to exercise the exception workflow. They are unsuitable for assessing the student or measuring model accuracy.

![Controlled run showing the held point](docs/images/luna-controlled-queue.png)

Open the identified point to see the corresponding page and compare the checks. While the decision is open, the disputed question and script totals stay blank. The teacher can revise any carried marks.

![Controlled disagreement opened in review](docs/images/luna-controlled-review.png)

## Chemistry exercise

The launcher loads the supplied 20-mark guide and the 48 synthetic answer images from papers C through H into newly issued, individually coded forms. It creates a local practice stack. This tests the dashboard workflow with re-rendered images. The earlier standalone benchmark used the answer images directly.

| Check | Observed outcome |
| --- | --- |
| PDF intake | 18 pages assigned to six scripts. No unassigned page. |
| Marking | All 48 question regions reached the simulated transport. 120 point decisions were stored. |
| Forced discrepancy | One point had a 0 versus 1 split. Another question consistently scored zero and received an extra check. The controlled run used 97 simulated calls. |
| Automatic confirmation | Five scripts confirmed. One script retained 19 decisions with the remaining point open. The held script could not produce a marked PDF. |
| Review controls | Direct navigation to the point and source page worked. The application blocked bulk approval of the disputed point and enabled confirmation after a teacher decision. |
| Virtual F100C1 | A separate local exercise generated three-page plans for each of the five confirmed scripts. The held script was excluded. Physical hardware was not tested. |

The 119 verified points and single exception demonstrate the injected test conditions. They say nothing about how often Luna will agree with a teacher.

## Engineering checks

- The original 670 backend tests passed in five groups. All 13 additional tests passed, including a real HTTP upload into the test application. Tests were run in stages with focused reruns after fixes.
- All 172 frontend tests and 13 Chromium browser tests passed. The frontend build, offline demo build, lint, formatting and type checks passed. Backend checks included Ruff, mypy, migration tests and third-party notice verification.
- The overlap test requires two model calls to be in flight together. The retry test interrupts an API request and checks previously saved questions. The direct named-paper test fails if a local reader is called.
- The desktop browser check opened the source page from the flagged link. At a 360-pixel viewport, the Scans page measured 360 pixels wide.
- A clean extraction in a path containing spaces installed the frozen Python dependencies from cache and started the local web server and background worker. Dashboard and health requests succeeded. This was a Linux test of the Python launcher with a placeholder credential. Windows batch execution and the first online dependency download remain untested.

## What needs a live trial

No external model responses were requested for these tests. The deployment still needs a working project key, model access, billing and a network connection. Repeated readings can agree on an incorrect score. Benchmark the confirmed and held points against independent teacher decisions, especially diagrams, omissions and low-contrast handwriting. Track false confirmations, teacher review time, total API usage and elapsed time before adopting automatic confirmation for real students.

## Repeat the key checks

From the backend folder with the development dependencies available, run

```powershell
uv run --frozen python -m pytest -q tests/test_chemistry_practice.py tests/test_luna_verification.py tests/test_openai_marking.py
```

These tests use isolated test databases and substitute model responses. For the live exercise, follow [START-HERE.txt](START-HERE.txt). The ZIP contains the complete source, the prebuilt frontend, the synthetic practice set and a SHA256SUMS.txt manifest. It excludes credentials, runtime databases, private school scans, Git history and installed dependencies.
