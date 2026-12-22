# Using GPT-6 Luna in Margin

Margin can use GPT-6 Luna as the primary marker for issued question papers, across subjects.
It starts with **two separate reads by the same model per eligible question**. These can
agree on a mistake. Measure agreement against teacher-marked papers before enabling
automatic confirmation. The offline demo uses preset results.

## Verification and parallel marking

The ZIP includes a [practice launcher](../START-HERE.txt). The school installation below
keeps local transcription by default. For either path, select **Scans → Set up marking and
return** and approve the automatic policy before the stack starts. The approval binds the
model ID, verification policy and direct-read mode. Review older or interrupted runs separately.

The worker checks the QR pair against the issued page, prepares the answer boxes locally and
submits up to four questions from the current script at once. Within one question the checks
are sequential. Each uses fresh context. The first response is never shown to the verifier.
Database writes remain on one thread. A finished question is saved before the worker advances.
In-flight requests can be repeated after a crash. Other scripts remain eligible during review.

| Finding | Action |
| --- | --- |
| Marks agree, evidence is present, category agrees and each confidence is at least 0.95 | Eligible for automatic confirmation subject to all page, policy, roster and rubric checks |
| Drawing or printed figure | Require a third spatial check before automatic confirmation. For a single answer crop, include overlapping close-ups where safe. Keep any reference last. |
| Whole question scored zero or an omission proposed | Require a third visual check for missed credit before automatic acceptance |
| Same marks with different explanations of error category | Check again and require at least two matching categories |
| Any conflicting score, unreadable evidence or confidence below 0.95 | Keep the point open. A majority cannot override a score disagreement. |
| Teacher-only point, invalid crop, missing page, linked criteria, model change or service failure | Hold unsafe work or retry through the job queue. Check the script status as well as open points. |

On an eligible held script, verified independent points carry forward. A disputed point has
no proposed score, cannot pass bulk acceptance and prevents confirmation until decided.
The review page includes the spatial observation when available and shows each check's score, confidence and category next to the source page.
Automatic confirmation never releases portal results. The confidence cutoff is an engineering
rule. It does not measure accuracy. Audit a sample of accepted work and all high-impact errors
on teacher-scored material before adopting automatic marking.

`MARGIN_OPENAI_PARALLEL_QUESTIONS` accepts 1 through 8 per worker. Use one worker and reduce
the limit if the project is throttled. A higher limit can increase request bursts. Two to
three calls per eligible question plus any retries count toward usage. No speedup is guaranteed.

`MARGIN_OPENAI_DIRECT_NAMED=true` skips whole-page transcription for issued, individually
coded papers when OpenAI marking is active. It requires two matching codes for the assigned
sheet at crop time. No whole-page transcript is available in the review desk in this mode.
Other flows including photocopy masters and scheme drafting still use local models.

## First run on Windows

Use the [normal installation](INSTALL.md) with Ollama running and the local reader installed.
Keep the local model URL on the school network. Start with a separate practice database,
fictional students and a fresh exam. Back up school data before updating. Stop the previous
launcher and worker. Only one launcher should own the database.

1. Check that the school has approved external processing for the material. Switching the
   marker affects **all eligible jobs on this installation**, including pending jobs.
   Leave the school installation in local mode if permission is unclear.
2. Obtain a project key from [OpenAI API keys](https://platform.openai.com/api-keys).
   Use a dedicated project with model read and Responses creation access. Check API billing
   and usage limits. A chat subscription alone does not configure the server.
3. In PowerShell, from the installed Margin repository, run the following command.

   ```powershell
   python scripts/run.py --marker gpt-6-luna --rebuild
   ```

4. Enter the key only at the hidden terminal prompt if requested. The override lasts for
   this launch. The launcher passes the settings to the web process and worker and excludes
   the project key from npm's environment. The browser never needs the key.
5. Sign in. Check the dashboard for the worker, reader and OpenAI access. A metadata check
   verifies visibility of the model, without sending an answer. It cannot verify quota,
   marking quality or permission to generate responses.
6. Approve the marking guide, issue a **named question paper**, and scan both codes on
   each side. Keep writing inside the answer boxes. Choose teacher review for the first run.
   Upload under Scans, complete any outstanding page checks, then start marking.
7. Compare the evidence and marks with an independently marked copy, including wrong answers,
   diagrams, uncertain handwriting and blanks. Check every point, the total and the provider's
   actual usage. Only a separate release action makes results visible to students.

## What leaves the school

| Step | Processing |
| --- | --- |
| Register, candidate number, names, page matching, transcription | Existing school database and school reader |
| Marking | HTTPS to api.openai.com with the subject, question, eligible criteria and rules, answer box images and optional reference figure |
| Results and return | Local validation, teacher review or approved stack policy, local storage and virtual F100C1 planning |

Whole scans, identity headers, local transcript text and the student register are excluded
from the cloud marking request. The cloud marker assesses the original cropped handwriting.
A transcription edit alone does not change those pixels. Check the proposal against the
original and correct the score during review. No cropper can remove personal information
written **inside** an answer box, reference figure, question or rubric. Keep such work local.

Only verified issued boxes can go to OpenAI. Loose pages, missing or mismatched codes,
unsafe alignment, unreadable crops, or a region with a detected barcode can require review.
A question can span up to four boxes. The worker does not send a whole-page fallback.
Teacher-only points are excluded. Missing proposals stay open for review. A whole-question zero needs a third visual check. Conflicting scores and low confidence prevent automatic confirmation.
The virtual pen uses confirmed results. No physical device is activated.

Requests set `store: false`. This alone does not guarantee zero retention.
Review [OpenAI data controls](https://developers.openai.com/api/docs/guides/your-data)
and the school's agreement before using any real student work.

## Switching models

Stop the launcher first. For a tested replacement supporting image input and strict JSON
schemas on the Responses API, substitute its exact GPT model ID after `--marker`.
To switch back to the installed local marker, use the following command.

```powershell
python scripts/run.py --marker ollama
```

For repeated use, set these values in the installation's private server configuration.
Provide `MARGIN_OPENAI_API_KEY` separately via a protected server environment. Never put it
in Git, a screenshot, a frontend configuration file, a shared support bundle or a command
line. The school reader remains required outside the named-paper shortcut. A conventional local-only installation
uses `MARGIN_MARKING_PROVIDER=ollama` and needs no external key.

```dotenv
MARGIN_AI_BACKEND=ollama
MARGIN_MARKING_PROVIDER=openai
MARGIN_OPENAI_MODEL=gpt-6-luna
MARGIN_OPENAI_PARALLEL_QUESTIONS=4
MARGIN_OPENAI_DIRECT_NAMED=false
```

Restart the server **and** worker after changes. Keep `MARGIN_ALLOW_PUBLIC_MODEL_HOST=false`.
The OpenAI client has a fixed destination, separate from the local reader URL. A different
API protocol needs a new adapter. Never put an OpenAI credential on a third-party server.

## When the provider changes

- The dashboard, Marking and administration views display any shutdown date returned by
  the model metadata endpoint. Checks are cached for up to a minute per web process.
  Absence of a warning does not guarantee continued availability. Monitor the project's
  notification email and [API retirement schedule](https://developers.openai.com/api/docs/deprecations).
- If the service becomes unavailable, jobs retry with backoff. The worker does not
  silently switch models. Once access is restored or a replacement configured, choose
  **Retry failed jobs** in Paper stack. No re-upload is needed for retained scans.
- Same-model retries reuse completed questions. A different marker starts a new run on
  an interrupted script and preserves the previous proposals for audit. A changed model
  version during an incomplete run blocks mixing. Select a tested, distinct model ID to
  restart that work. Completed or confirmed scripts are left alone.
- Changing the configured cloud model or moving between cloud and local pauses automatic
  confirmation under the previous policy. Check sample results, then approve the return
  method again for future scripts. Review interrupted scripts individually. If fairness
  requires one model for a class, review the previously completed scripts separately.
- The API check may fail because of permission, connectivity or a retired model. Check
  the project, model ID, billing and network before retrying. A model access check does
  not spend generation tokens. Repeated marking calls can incur additional charges.
