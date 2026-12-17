# Margin | Teacher workflow and pilot checklist

## What the teacher sees

1. Choose **New exam**, a class and a subject. Prepare and check the mark scheme.
2. Collect scans. For two-sided work, give each side its own numbered QR answer page. Capture both sides with the school's duplex scanner or photograph them separately. Keep student code, exam and page number together. Do not pair pages by stack order.
3. Check the scan inbox. Open the original and verify the student's identity against the register before selecting a student. For a spare sheet, enter the answer-page number. The scanner's source index may differ from that number. For a [photocopy master](PILOT_GUIDE.md), the QR fixes the exam and identifies the page or continuation sheet. Check the batch and scan number in the confirmation before re-marking. Leave uncertain matches in the inbox.
4. Check orientation and missing pages. Use the queue to find a student or see only work ready to review. Inspect the original for uncertain writing, diagrams and method marks. The teacher decides the final mark.
5. Check the class results against the register. A count of 20 confirmed out of 20 received does not resolve five missing scripts in a class of 25. Resolve missing pages and absences before release. Confirmation and release are separate steps.
6. Choose a feedback slip or a full reprint. If the queue says the outcome is uncertain, inspect the output tray and printer job history. Retry the existing job only after reconciling what actually printed. A fresh “Print all” request can produce extra copies.

## Upgrade precautions

- Back up the database and files together and rehearse restoration in isolation using [the installation guide](INSTALL.md). Keep one protected copy off the school machine. Use synthetic records in development environments.
- Old sign-in slip PDFs without issuance metadata are blocked. Collect outstanding paper slips securely. For students who still need an initial sign-in slip, issue a fresh one with the authorised reset workflow. Resetting a PIN invalidates sessions. Do not reset an entire class to solve a single lost slip.
- A changed PIN, disabled account or lost access to one student prevents retrieval of the complete multi-student PDF. Split large classes into smaller batches if individual reissues are frequent. Access checks do not erase files or recall paper already printed. Protect the data directory, backups, printer spool and printed slips. Establish a retention and deletion policy.
- A school using a new subject profile should first validate transcription and marking on local handwriting. The sample demo still covers three subjects. A classroom trial requires the real installed model and each subject's own rubric.

## Failure drills before live use

Use fictional records and sacrificial copies. Record the build, device, class size, model, rubric version, elapsed time, expected outcome, observed outcome and teacher sign-off. Stop the trial on a wrong identity, missing original, unauthorised access, unconfirmed release or unaccounted print.

| Drill | What to verify |
| --- | --- |
| 100 scripts with two numbered sides each | Reconcile all 200 sides to the source manifest. Check each student, exam, side and position. Separately run shuffled, upside-down, blank, missing, duplicate and illegible sides. Hold unresolved pages for human review. |
| Conflicting identities | Include students with the same name, a spare sheet, a QR from another class and a swapped back page. Compare the original to the roster before assignment. A valid QR alone cannot detect a student writing on the wrong sheet. |
| Lost connection | Interrupt upload, page checking, print acknowledgement and result export in turn. Reconnect and reconcile job IDs. Check for extra copies and lost or repeated actions. Reopening a tab or changing selection may create a new print request. |
| Printer jam or power failure | On test stock, interrupt a batch at a known student boundary. Compare the queue with physical output. Check the first and last returned IDs and all intermediate pages. An uncertain job needs manual reconciliation. |
| Simultaneous teachers | Use two sessions to review the same script, deliberately reopen a confirmed script, change a class assignment and disable an account after queueing an export. Verify the audit history and check that old files and marks cannot be released in error. |
| Slow or stopped model | Stop the model during transcription and marking. Restart it and check recovery, outstanding review work, manual fallback, and the absence of invented marks. Test a long essay and a diagram-heavy paper separately. |
| Storage and recovery | On an isolated copy, constrain disk space and interrupt a worker. Verify that intake failures are visible. Restore to another directory, compare file hashes and record counts, then open a sample of scripts and regenerate results. |
| School peak load | Measure median and 95th percentile queue and review times with the expected concurrent classes and teachers. Record CPU, RAM, disk growth and failed jobs. Repeat with internet disconnected on the local network. Set acceptable turnaround with the school before rollout. |

## Evidence for each subject

Have two teachers independently mark a held-out set before seeing suggestions. Adjudicate disagreements. Include short answers, essays, calculations, diagrams, alternative methods, bilingual writing and difficult handwriting as appropriate. Measure exact agreement, agreement within one mark, mean absolute difference, over-marking, under-marking, skipped items and teacher correction time. Report denominators separately for each subject, question type and response language. Review the worst disagreements. Keep difficult items in manual review until teachers accept the evidence. Repeat when a model, prompt, rubric, scanner or profile changes.

## Boundary of the physical prototype

The existing F100 design specifies single-sided loose A4 sheets. Software support for two numbered pages cannot flip paper. Use duplex scanning and a separate feedback slip for an initial school trial. The custom plotter still requires guarded transport, double-feed and jam tests, orientation checks, registration measurements, dry-time testing and an independent check that only the intended original receives ink. Start with the pen removed and increase from one sheet to 10, 25, 50 and 100. Keep original examination papers out of the prototype until physical recovery and reconciliation are demonstrated.
