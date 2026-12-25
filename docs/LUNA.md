# Using GPT-6 Luna in Margin

Margin can use GPT-6 Luna as the primary marker for issued question papers, across subjects.
It starts with **two separate reads by the same model per eligible question**. These can
agree on a mistake. Measure agreement against teacher-marked papers before enabling
automatic confirmation. The offline demo uses preset results.

> **Status in v10.2**
> - **Implemented:** the administrator controls, the budget, the pause and the connection test.
> - **Tested with simulated replies only.** No version since v9 has made a live request.
> - **Off by default.** A new installation authorises USD 0.00 and sends nothing.
> - **Local marking with Ollama needs none of this** and costs nothing.

## Turn on cloud marking

Three things are needed: an API key and the model's prices on the server, and an amount
authorised by a Margin administrator. Teachers cannot authorise spending.

### 1. Prepare the provider account

1. Create a separate project at [OpenAI](https://platform.openai.com/) for Margin, with
   billing, and create a key for it. A chat subscription does not include API access.
2. **Set a spending limit or alert in that project.** Margin's limit is a local safeguard. It
   cannot stop charges made with the same key elsewhere, and it is not a provider billing
   ceiling.
3. Read the current price of the model on the
   [pricing page](https://developers.openai.com/api/docs/pricing).

### 2. Configure the Margin computer

Open the private settings file from the Margin folder in Windows PowerShell:

```powershell
notepad .env
```

Set these lines, with your own key and the current prices in US dollars per million tokens:

```dotenv
MARGIN_AI_BACKEND=ollama
MARGIN_MARKING_PROVIDER=openai
MARGIN_OPENAI_MODEL=gpt-6-luna
MARGIN_OPENAI_API_KEY=your-key
MARGIN_OPENAI_PRICE_INPUT_USD_PER_MTOK=
MARGIN_OPENAI_PRICE_OUTPUT_USD_PER_MTOK=
```

- **Prices.** On 25 December 2026 the provider listed `gpt-6-luna` at USD 0.10 for input and
  USD 0.50 for output. It listed cache writes at up to USD 0.25 per million input tokens.
  Margin records one input price, so enter the highest input rate that can apply to you.
  Prices change: check them yourself. Margin never supplies a price.
- **The key stays on the server.** `.env` is ignored by Git and by Docker builds. Do not put
  the key in a screenshot, a message or a command line. Margin does not store it in the
  database, show it on a page, or include it in a backup.
- **To avoid a key on disk,** leave that line out and start Margin with
  `python scripts/run.py --marker gpt-6-luna`. It asks for the key without showing it and
  keeps it only until Margin stops.
- **Local reader.** Cloud marking still uses Ollama to read pages and names. Keep it running,
  or set `MARGIN_OPENAI_DIRECT_NAMED=true` and use named papers only.

Stop Margin and start it again after any change:

```powershell
python scripts/run.py
```

### 3. Authorise an amount

1. Sign in as an administrator and open **Settings → AI Model & Spending**.
2. Check the model, the prices and that the API key shows as configured.
3. Enter the **total** amount, tick the confirmation and choose **Authorise**. The amount is
   the total since installation, not an addition. Start small.
4. Choose **Check access (no charge)** to look up the model. It sends no student work and starts
   no paid generation. The optional paid test sends one generated picture. It asks for its
   own approval and counts against the same amount.

| What the page shows | Meaning |
| --- | --- |
| Estimated spending | Reported tokens at the configured prices. The provider's invoice decides |
| Sent, waiting for a reply | Reserved for requests in progress |
| Cost not confirmed | Requests that ended without a usage report, counted at their full reservation |
| Remaining | Authorised total minus the three amounts above |

### How the limit works

- **Reserved before sending.** Margin reserves the highest expected cost of a request in one
  database step. Several workers cannot spend the same dollar. Requests that do not fit are
  not sent.
- **Settled afterwards.** A usage report replaces the reservation with the reported cost. A
  lost reply, a time-out or a missing report keeps the full reservation.
- **Refused by the provider before any work** (a wrong key, no permission, an unknown model
  or a rate limit): the reservation is released.
- **When the amount runs out,** marking waits. Scans and finished questions are kept, no
  answer becomes a zero, and readings already paid for are not bought again. Raise the total
  and the work continues by itself, normally within five minutes.
- **Pause cloud marking** stops every new request at once. A request already sent finishes
  and is counted. Resume when ready.
- **A changed model or price needs a new authorisation,** even for the same amount.
- **Every change is audited** with the administrator, the time and both amounts.

### If something is wrong

| Message | What to do |
| --- | --- |
| Margin does not start and asks for `MARGIN_OPENAI_API_KEY` | Add the key to `.env`, or choose `MARGIN_MARKING_PROVIDER=ollama` |
| Prices are not configured or not valid | Add both prices, above zero, and restart |
| No amount is authorised | An administrator authorises an amount |
| The model or its prices changed | Check them, then authorise the total again |
| The key was refused | Correct or replace the key in `.env` and restart. Waiting papers resume |
| No permission or model not found | Check the project's access and `MARGIN_OPENAI_MODEL` |
| Quota or rate limit | Check the provider's billing and limits, or lower `MARGIN_OPENAI_PARALLEL_QUESTIONS` |
| Margin does not start and names a price | The price is zero, negative or not a number. Correct it |

If a key may have been exposed, revoke it at the provider first, then replace it in `.env`.

## Verification and parallel marking

The ZIP includes a [practice launcher](../START-HERE.txt). The school installation below
keeps local transcription by default. For either path, select **Scans → Set up marking and
return** and approve the automatic policy before the stack starts. The approval binds the
model ID, verification policy and direct-read mode. Review older or interrupted runs separately.

The worker checks the QR pair against the issued page, prepares the answer boxes locally and
submits up to four questions from the current script at once. Within one question the checks
are sequential. Each uses fresh context. The first response is never shown to the verifier.
Database writes remain on one thread. A finished question is saved before the worker advances.
A reply that reached Margin is kept until its question is finished, so a restart does not buy
it again. A request interrupted before its reply arrived is sent again and may be charged
twice. Other scripts remain eligible during review.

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
2. Follow [Turn on cloud marking](#turn-on-cloud-marking) with a small amount.
3. Sign in. Check the dashboard for the worker, the reader and OpenAI access.
4. Approve the marking guide, issue a **named question paper**, and scan both codes on
   each side. Keep writing inside the answer boxes. Choose teacher review for the first run.
   Upload under Scans, complete any outstanding page checks, then start marking.
5. Compare the evidence and marks with an independently marked copy, including wrong answers,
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

For repeated use, set the values in `.env` as described in
[Configure the Margin computer](#2-configure-the-margin-computer). A local-only installation
uses `MARGIN_MARKING_PROVIDER=ollama` and needs no external key.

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
  not spend generation tokens. No check is sent while cloud
  marking is locked or paused. Repeated marking calls can incur additional charges.
