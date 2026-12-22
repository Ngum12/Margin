# Margin Studio  |  Paper stack pilot

Use a new practice exam and copies for the first run. Keep the originals and an independently marked set for comparison. The test model demonstrates the screens. It cannot authorise automatic results.

## Choose a marker

The instructions below use local models. For cloud marking, follow the [Luna setup and
switching guide](LUNA.md). The direct named-paper option skips local transcription. Cloud checks use two or three visual assessments per eligible question. The zero-score rule in the local table below applies to local models.

## Set up once for the school

1. Use the installed Margin server with its worker running. For a fresh installation follow docs/INSTALL.md. The Studio demo uses temporary data. Never put school records in it.
2. In the installed project's .env, check MARGIN_AI_BACKEND=ollama and MARGIN_MARKER_EVIDENCE=lines. Both reader and marker need locally installed image-capable models. The example config uses qwen3-vl:4b-instruct for MARGIN_READER_MODEL and MARGIN_MARKER_MODEL. No weights or model service come with this kit. Keep existing credentials and data paths. Restart after changes.
3. In Settings → Scanner and printer, enable Watch the scan inbox. Aim the copier's scan-to-folder function at the displayed folder. Restrict access to school staff. Send a test scan. Set A4 duplex capture with both QR codes visible, one page image per face. Disable blank-side deletion for issued pages. For a first test without a copier use PDF upload under Scans.
4. For printed copies configure a PDF-capable IPP printer, test its connection, choose duplex where supported and print a test page. Use a secure tray. The printer does not sort, staple or match originals to slips. The built-in virtual F100C1 can run without an IPP printer.

## One approval per exam setup

1. Choose the class, subject and language. Upload the marking scheme, or save the questions and choose **Draft a mark scheme from my questions**. Verify every point, accepted alternatives, totals, dependencies, and any teacher-only criteria. Resolve uncertain text such as [?]. Save and mark the exam ready.
2. Choose **Drawing** for maps, graphs, diagrams and constructions, **Working** for handwritten steps. Use observable criteria such as “both axes labelled with quantities and units”. Put subjective or precision-sensitive work under teacher review. Existing teacher-only rules are respected.
3. In **Question paper** choose **Named papers**, no extra continuation sheets, and **Issue paper**. Use the issued PDF for the students. Preview the answer spaces. Keep work in its box. Each printed side needs its own page identity. Do not photocopy a named sheet for another student. A shared master or loose pages can need identity checks.
4. Open **Scans → Paper stack → Set up marking and return** before scanning. Teacher review is the default. Choose automatic marked PDF first and approve. For a tested printer, full reprint sends marked copies and feedback sends slips. A PDF is available in Results on demand. The policy only covers new runs. Existing grades are left alone.
5. Load the scanner, start duplex scanning and leave Margin running. The browser can close. Return to **Paper stack** on Scans or Marking. Received counts scripts, not sides. A ready result can also need a printer check. Check unplaced pages separately and compare the register with expected attendance. Results are private until explicitly released.

## Use the integrated virtual F100C1

Open **Scans → Paper stack → Set up marking and return** on an approved live practice exam. Choose **Automatic · Virtual F100C1**, then **Approve automatic marking**. The school server, worker and local models must remain available. The browser may close. The setting applies to new AI runs. The worker also prepares virtual strokes for existing confirmed scripts in this exam. It leaves their marks unchanged.

The dashboard displays the queue on Scans and Marking. Watch a script, pause, replay or choose a page to see its final marks. A replay reads the existing plan. Processing continues independently of the animation. A simulated script never increments the physical print counter. Student release remains separate.

For a named A4 paper with one registered box per question, each one-mark Luna criterion can point to a word, value, line end, connection or diagram label. Coordinates refer to the answer crop. The crop hash and both page codes protect against changed scans. Every reading must support the same decision and a nearby target. Margin checks for local ink and looks for pen clearance within 9.5 mm. An absent, uncertain or crowded detail receives a margin mark when space allows. A margin cross indicates lost credit without attributing the loss to a particular word. A held plan never sends a stroke to a device.

This placement path covers single-box questions without a separate printed reference figure on that page. Multi-mark criteria, local transcription and unsupported layouts retain their existing grouping or review behaviour. A line break does not earn a tick. The virtual path is a simulation, and the ink mask can miss faint strokes or mistake printed lines for handwriting. Never use a successful simulation as evidence of calibrated hardware.

The worker checks page ownership, order, active paper mapping, review status, totals and scan integrity. When template spacing differs, the fallback requires strong, distinct labels in order. Each complete pass contains pen-down polylines in A4 millimetres. The pen lifts between paths. The virtual service stores one current result per script in the school database. Access follows the existing teacher permissions. Reopening a script blocks the old result. A new confirmation triggers fresh planning.

A placement hold keeps the entire script off the pen. Check page identity, printed labels, scan quality and free margins. After a temporary file access failure, restore access and select **Retry failed jobs**. For unsupported layout, comments or score rules, use the normal review and PDF workflow. Keep the review setting for work outside this pilot.

## What happens when something goes wrong

| On the board | What Margin does | Teacher action |
| --- | --- | --- |
| Missing, conflicting or unplaced page | Keeps the page out of automatic confirmation. Complete unrelated scripts can continue. | Match both sides against the original. Correct the page or rescan only what is needed. |
| Zero on any whole question, even a blank | Holds the script for review. | Inspect the answer, scheme and any follow-through marks. Confirm or correct. |
| Image or evidence check | For visual work the system looks for two matching corner codes, crops the issued answer and runs two prompts. Missing crops, disagreement or low confidence prevent automatic confirmation. | Compare the proposed evidence with the actual drawing or working. Check anything outside the box. |
| Failed AI job | Retries transient errors, keeps completed questions, then lists exhausted jobs. | Restore the model service. Use **Retry failed jobs** once for eligible jobs. Manually held work stays separate. |
| Printer unknown | Keeps the result. Avoids blind resubmission. | Check the output tray and printer queue before authorising a reprint. |
| No progress across the class | A shared outage can affect the entire queue. | Check server, worker, scanner folder, disk space and local model. Restart the server after resolving the cause. |

A teacher can confirm a held script after review. Check the current print queue before making an extra copy. Switching to teacher review leaves queued print jobs intact. Old work, reruns and reopened scripts can require manual confirmation or printing. Portal release is separate from confirmation and printing.

## What the marks mean

The policy requires evidence and at least 0.95 confidence on qualifying checks. With the v5 cloud marker a clear, unanimous one-mark diagram credit with two readings at or above 0.95 and one from 0.85 to below 0.95 may be checked again. A fourth supported, clear reading at or above 0.95 is required to resolve that outlier. Review retains all four confidences. This rule never resolves a zero, conflicting mark or hidden feature. It checks the issued pages, question mapping, source of the transcription, cited text, score consistency and teacher-only rules. The threshold is a model estimate, not an accuracy measurement. Both image readings use the same model and can agree on an error. Text checks cannot prove that the model transcribed handwriting correctly. A missing QR, large skew, an answer on the wrong page, a second method or a subtle drawing may need a teacher.

Review shows visual evidence and holds. Feedback combines the recorded deduction with a suggested practice step in English or French. Guidance is rule-based. Teacher comments take priority. Check sharing settings before distributing the scheme. Confirmed marks can appear on red-pen PDFs, feedback slips and school spreadsheets. Automatic decisions have a distinct audit record and are excluded from teacher-labelled training exports.

## Before using real grades

For each subject and language, compare a representative set with two teachers' reconciled marks. Include blank answers, substantial wrong answers, correct alternatives, faint text, scale errors, swapped pages, second sides and crossed-out work. Record wrong identities, false automatic confirmations, per-point differences, time saved, held proportion and duplicate output. Investigate every wrong identity and unsupported award. Keep consequential exams in teacher-review mode until the school has evaluated the model and approved its own criteria. Repeat after changing prompts, models, printers or paper layout.

For an actual F100C1, the next validation is on sacrificial paper. Verify alignment, page tracking after jams, hardware interlocks, pen lift and output sensors before connecting any ink command. This build contains no driver for marking originals.
