# Bulk analysis — design

Decided with the owner on 2026-12-02 (all four recommendations accepted):

1. On the **workspace page** and on the **partner API**.
2. Two modes: **Economy** — the AI text work goes through the provider's batch mode, 50 % cheaper,
   results within 24 h (usually within an hour); **Now** — the normal price, results as fast as
   the checks run.
3. The customer's bill follows our cost: an economy call is costed at the batch price and the
   usual markup is added on top, so the customer's AI line halves too.
4. A check costs the same plan units as the same check run by hand.

## What a run does

A **bulk run** belongs to one workspace. It has a mode, a set of **checks** and many files.

Checks (the same analysers as the workbench's "All at once", run the same way and stored in the
same places, so every result appears in History like a hand-run one):

| check        | service                       | stored in                         |
|--------------|-------------------------------|-----------------------------------|
| `factcheck`  | `factcheck.run_factcheck`     | `audio_jobs.kb_check`             |
| `semantic`   | `semantic.analyse` (text)     | `audio_jobs.semantic`             |
| `summary`    | `summarise` (one recording)   | `call_summaries` row              |
| `crm`        | `crm_extract.fill` (primary)  | `crm_results` draft               |
| `score`      | `scoring.run_scoring`         | `audio_jobs.scoring` — after fact-check and tone, because the rubric's measured rows read them |

Per file: store the audio → transcribe (real time, normal price: speech-to-text has no batch
discount in our providers) → run the checks → done. Units: one `analyses` unit for the upload
and one per check, reserved when the file is added, exactly as the workbench charges.

## Where the batch happens: one seam

Every analyser reaches a model through `llm.call_tool`. A bulk run in economy mode runs its
analysers inside `llm_batch.scope(...)` (a context variable). Inside the scope, `call_tool`
does not call the provider: it hands the request to `llm_batch`, which

1. derives a **request key** (hash of workspace, recording, feature and the exact request);
2. looks it up in `llm_batch_requests` — a finished answer is returned at once (no second
   payment), a pending one is waited for, a new one is stored `queued`;
3. waits until the answer arrives.

Two worker duties drive it: `batch_flush` submits the queued requests of each workspace as one
Anthropic Message Batch, and `batch_poll` checks the submitted batches and, when one ends, stores
every answer, writes its `llm_usage` row (`batch = true`) and wakes the waiting analysers.

The analysers do not change. A check whose fact-check needs two rounds (find claims, then check
them) simply waits twice: the second round goes into a later batch.

**Restarts.** Nothing that matters lives only in memory. After a deploy the worker re-runs every
unfinished file from its stored transcript; each analyser call finds its stored answer (done) or
its stored request (still in a batch) by its key, so a restart never pays twice and never loses
a batch.

**Only Anthropic in version 1.** A workspace whose text AI resolves to another provider runs its
calls at the normal price inside the same run (OpenAI and Gemini have batch modes too; their
adapters are not verified with real keys yet).

## Money

* `llm_usage.batch` marks a call made through a batch.
* `ai_prices.batch_discount_pct` (default 50) — the provider's batch discount, editable like any
  price. `usage_price` takes it off the token cost of a batch call; the markup applies as usual.

## Routes (workspace and partner API)

The same routes serve the workspace page and, under `/v1`, a server holding the workspace's API
key (`X-API-Key`):

| Route | |
|---|---|
| `POST /bulk` | `{mode: "economy" \| "now", checks: [...], name?}` → an open run (201). Refuses what the workspace cannot run before anything is stored: fact-check with no knowledge base (409), a score with no rubric dimensions (409), a feature switched off for the workspace (403). |
| `POST /bulk/{id}/files` | multipart `file` (+ optional `external_ref`, echoed back) — one file per request, ≤ 100 MB, ≤ 200 per run. Pays the file's units now. |
| `POST /bulk/{id}/start` | the worker begins; no more files after this. |
| `POST /bulk/{id}/cancel` | files not yet transcribed are not started; finished ones keep their results; answers already requested from a batch still arrive. |
| `GET /bulk` | the workspace's runs with counts. |
| `GET /bulk/{id}` | the run, every file (`job_id` = its recording) and each check's state (`running \| done \| error \| skipped`), plus `ai_requests` (queued / in a batch / answered) for an Economy run. |

Another workspace's run is a 404 everywhere. Results are read where they always are, with the
same key: the recording (`GET /recordings/{job_id}` — transcript, `kb_check`, `semantic`,
`scoring`; History in the workspace), its summary (`GET /summaries/{summary_id}`, id in the item's
`checks.summary.summary_id`) and its CRM draft (`GET /recordings/{job_id}/crm`, id in
`checks.crm.crm_result_id`).

**Metadata and reports (2026-12-08).** `POST /bulk/{id}/files` also takes `meta` — the call's
metadata as a JSON object (operator, queue, direction, start time, duration, `fields`); bad
metadata never refuses the file (the item carries `meta_error`). Stored in `call_meta` for the
embedded report, `docs/REPORTS.md`.

**Audio keeping.** A bulk file's audio is kept for the workspace's `audio_days`
(`GET/PUT /bulk/settings`, Bulk tab or the report widget's Settings; 7 to 90 days, default 90;
owner changes it), not the global Storage setting. After that only the file goes; transcripts,
scores and metadata stay. Since 2026-12-08 no audio in CQ outlives 90 days ("forever" is gone).

**Calls a tenant's system sends every night** (`POST /v1/calls/audio`, `docs/REPORTS.md` §1) become
items of an automatic run per arrival day (`origin = 'intake'`), with the checks and the mode from
the report widget; a re-score from the widget is a run of `origin = 'rescore'`. Both appear in the
Bulk tab's list like any run.

## Statuses

* A file's recording waits as **`waiting`** until the worker reaches it. Never `queued`,
  `transcribing` or `analyzing`: the api's startup sweep fails those as interrupted, which would
  turn every waiting file into an error on each deploy.
* Item: `queued → transcribing → checking → done`, or `error` (transcription failed, or nothing
  was said), or `cancelled`. A check that fails is recorded on its item; the other checks of that
  file carry on, and the file still ends `done`.

## Limits

* Up to 200 files per run, up to 100 MB each, added one file per request (the page uploads them
  one by one with a progress bar; one huge multipart request would hold everything in memory).
* Transcription: 3 files at a time per worker. Now mode: 2 files' checks at a time.
* A batch that the provider expires (24 h) fails its checks; the file shows which, and the check
  can be run again by hand.

## Tone in bulk: the words only

The workbench's tone check has a second half, the voice, run by our own prosody model on the
stored audio. It costs no tokens and cannot be batched, but it decodes the whole file in memory;
two hundred of them at once is a capacity decision, not a pricing one. Version 1 runs the words
(`semantic`, mode `text`) only.

## Not in version 1

* Batch mode for OpenAI / Gemini.
* Batch transcription.
* The voice half of tone (above).
* Re-running one failed check of one file from the run page (run it from History instead).
