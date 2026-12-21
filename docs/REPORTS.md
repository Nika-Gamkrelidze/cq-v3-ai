# Call reports — calls in, an embedded report (with its settings) out

For a tenant project (first: IRAO) that wants CQ to analyse a sample of its calls and a report page
inside its own application. Decided with the owner on 2026-12-07/08, then changed on 2026-12-08
(see §6): **the tenant's system picks the calls and sends them; every analysis setting lives in
CQ's embedded widget.** The tenant's own code keeps one setting: how many calls a day it picks.

Base URL: `https://ai.communiq.ge/api`. Every request in §1-§3 is made by the tenant's **server**
with the workspace API key in `X-API-Key`. The key never reaches a browser.

## 1. The nightly sender

Once a night (IRAO: 01:30 Tbilisi time, for yesterday), in this order:

1. **`GET /v1/calls/missing`** — what CQ still lacks from the last 7 days:
   ```json
   {"days": ["2026-12-05"],
    "audio": [{"external_ref": "1733563200.1042", "day": "2026-12-06"}]}
   ```
   `days` are days the sender never marked complete (step 3) — only after the first day it ever
   completed, so a new sender does not back-fill a week. `audio` are calls marked `picked` whose
   audio never arrived. Send yesterday plus these days, then this audio. This answer is the only
   retry mechanism: the sender keeps no bookkeeping of its own.
2. **`POST /v1/calls/meta`** — the metadata of **every** call of the day, up to 1,000 calls per
   request, with `"picked": true` on the calls the sender chose for analysis (§1.1).
3. **`PUT /v1/calls/days/{YYYY-MM-DD}`** — `{"calls": 1034, "picked": 52}`: every call of that day
   has been sent. Shown in the widget's Runs tab; a day never marked is listed by `missing`.
4. **`POST /v1/calls/audio`** — one picked call's audio per request (§1.2).

**Which calls to pick** is the sender's decision and its only setting ("calls a day"). IRAO's rule:
answered calls of 30 s or longer with a recording; step = ceil(eligible ÷ calls a day); every
step-th call of **each operator**, at least one per operator — so each operator is analysed in the
same share ("so we can measure their workforce", the owner, 2026-12-08).

### 1.1 Metadata — `POST /v1/calls/meta`

```json
{"calls": [
  {"external_ref": "1733563200.1042",
   "operator_id": "1042", "operator_name": "Nino B.",
   "queue": "500", "queue_name": "Claims",
   "direction": "in",
   "call_started_at": "2026-12-07T10:15:00+04:00",
   "duration_s": 245,
   "picked": true,
   "fields": {"crm_reason": "Claim status", "policy_type": "Auto", "resolved": true,
              "notes": "Customer asked about the documents…"}}
]}
```

| Field | | |
|---|---|---|
| `external_ref` | **required** | The tenant's id of the call — the SAME value sent with its audio. Up to 200 characters. |
| `operator_id`, `operator_name` | optional | The agent. `operator_id` is what the report groups by. |
| `queue`, `queue_name` | optional | The queue / line. |
| `direction` | optional | `in` or `out`. |
| `call_started_at` | optional | ISO 8601. Without a time zone it is read as Tbilisi time. The report's dates and the "day" of a call use it. |
| `duration_s` | optional | Whole seconds. |
| `picked` | optional | `true` when the sender will send this call's audio. Not sent = unchanged (new calls: false). |
| `fields` | optional | **Anything else**: CRM fields, outcome, tags… Any JSON object, up to 32 KB per call, stored **exactly as sent**. Any other top-level key is put in `fields` too. |

**Update rules.** Sending the same `external_ref` again updates it: a standard field that is sent
replaces the stored one; `fields` is merged key by key (`null` deletes a key). Re-sending a whole
day is safe.

**Answer** (`200`, also when some calls were refused):

```json
{"received": 1000, "stored": 999,
 "errors": [{"index": 17, "external_ref": "x", "error": "direction must be in or out"}]}
```

### 1.2 Audio — `POST /v1/calls/audio`

Multipart: `external_ref` (form field, required), `file` (the recording, up to 100 MB), optional
`meta` (the §1.1 object as a JSON string). CQ analyses it with the checks and the mode set in the
widget (§5), and keeps the audio for the widget's number of days (at most 90).

| Answer | Meaning |
|---|---|
| `201 {"status": "queued", "item_id", "job_id"}` | Received; it will be analysed. |
| `200 {"status": "already", ...}` | This call's audio arrived before. Re-sending is safe. |
| `200 {"status": "over_limit", "daily_max"}` | The widget's maximum calls a day is reached. The call is recorded, **not analysed**, and not asked for again. |
| `400` / `413` | No `external_ref`, an empty file, more than 100 MB. |
| `429` | The workspace's plan limit. Nothing is kept; the call is listed by `missing` and sent again the next night. |

Each file pays its plan units like a bulk file: one for the upload, one per check.

### 1.3 Sending past days again (a backfill)

When nights were missed, or a day went out with the wrong setting, a person at the tenant's system
picks past days and sends them again, now or with the next nightly run. It is the same nightly work
for each chosen day (§1 steps 2 to 4, with the sender's current rule), with one more form field on
every audio request:

`backfill_day` = the calls' own day, `YYYY-MM-DD` (not in the future).

* Each such day gets a run and a **maximum of its own**, so seven days sent in one night do not
  share one day's maximum and do not use up the maximum of the night's own day. Days may be sent in
  parallel, also beside the nightly run.
* The checks and the mode are the widget's settings at that moment.
* A call that arrived before is not simply `already`: what failed, was refused by the maximum, or
  is ticked in Settings now and missing, runs again from the stored recording. The answer is then
  `201 {"status": "queued", "again": true, "checks": ["crm"], ...}`, it costs one unit per check
  (one more when the call must be transcribed again), and the file just sent is dropped. A call with
  nothing missing still answers `already` and costs nothing.

**`GET /v1/calls/days?days=31`** (1 to 60) is the list to choose from, newest first, every date
from yesterday back:

```json
{"days": [{"day": "2026-12-20", "complete": true, "calls": 1010, "picked": 0, "received": 0,
           "analysed": 0, "failed": 0, "check_errors": 0, "in_progress": 0, "over_limit": 0,
           "missing": 0}]}
```

`complete` = step 3 was done for the day. `failed` = not transcribed; `check_errors` = analysed, but
at least one check failed; `missing` = picked, no audio. `missing` (§1 step 1) never lists a day that
was marked complete, however few calls were picked, so a day sent with a wrong setting has to be
sent again by a person.

### 1.4 Metadata with a bulk file

`POST /v1/bulk/{run_id}/files` (`docs/BULK_ANALYSIS.md`) also takes a form field **`meta`** as in
§1.2. That is the older, run-by-run way: the caller chooses the checks per run. The nightly sender
above does not need it.

## 2. Show the report — `POST /v1/reports/links`

The tenant's server asks for a link each time the report page is opened:

```json
{"parent_origin": "https://newirao.communiq.ge", "lang": "ka", "theme": "light",
 "weak_below": 70, "user": "Ika B.", "can_edit": true}
```

| Field | | |
|---|---|---|
| `parent_origin` | recommended | The origin of the page that will contain the iframe (scheme + host [+ port]). The report refuses to open inside any other site. |
| `lang` | optional | `ka` (default), `en`, `ru`. |
| `theme` | optional | `light` (default) or `dark`. |
| `weak_below` | optional | A call scoring below this is a "weak call" (default 70, 1-100). |
| `user` | optional | Who opens it. Every change made in the widget is logged under this name. |
| `can_edit` | optional | `true` lets this person change the analysis settings and the rubric (§5). Default `false`: view only. The tenant decides per person (IRAO: global admins). |

Answer:

```json
{"url": "https://ai.communiq.ge/embed/report#t=…", "expires_in": 60}
```

Put `url` in an iframe straight away. **It works once, within 60 seconds**; the report then keeps
its own session for about an hour while it is open. Ask for a new link on every page load; never
store or reuse one.

```html
<iframe id="cq-report" src="<url>" style="width:100%;border:0;min-height:900px"
        referrerpolicy="strict-origin-when-cross-origin"></iframe>
<script>
  // Optional: the report tells the parent how tall it is.
  addEventListener('message', function (e) {
    if (e.origin === 'https://ai.communiq.ge' && e.data && e.data.type === 'cq-report:height') {
      document.getElementById('cq-report').style.height = e.data.height + 'px';
    }
  });
</script>
```

Only the people allowed to see every operator's calls should reach this page (supervisors, QA).
CQ's superadmin can open any workspace's widget, with edit rights, from the console's tenant list
(**Open report**, `POST /admin/reports/{tenant_id}/link`); changes are logged as "CQ superadmin".

## 3. Calls the widget lists

Every call sent with §1.1 appears in the widget. One that was not analysed shows its state:
`not_picked`, `waiting_audio` (picked, audio not here yet), `in_progress`, `over_limit`, `failed`.

## 4. What the report shows

* **Overview** for the chosen dates: calls, calls analysed, average score, weak calls, the agents'
  tone, fact-check accuracy (when the workspace runs it).
* **Operators** and **Queues**: calls, analysed, average score, weak calls, the average of every
  scoring dimension, and the change against the previous period of the same length.
* **Group by any field**: every metadata field with up to 50 different values (for example a CRM
  reason) can group or filter the report. Long free text is shown only on the call.
* **Trend**: analysed calls and the average score per day.
* **Calls**: the analysed calls, or every call with its state (§3), with filters (dates, operator,
  queue, direction, a field, weak only); opening an analysed one shows its metadata, transcript,
  scorecard, tone, summary, fact-check, the filled **CRM form** and audio (audio is kept at most
  90 days; the call stays in the report after). The CRM form shows the reviewer's values where
  somebody corrected it in CQ's workspace, else the AI's, with the words of the call they come from.
  A check that failed for the call is named there with the reason.
  Send the audio as the PBX recorded it: a format browsers cannot play (raw GSM `.gsm`, a GSM or
  mu-law WAV, AMR) is played from an MP3 copy CQ makes on the first play.
* **CSV** download of every table.

Dates are the calls' own start times in Tbilisi time.

## 5. The widget's own tabs (settings live here)

* **Runs** — per call day (last 31 days): calls and picked as the sender declared them, audio
  received, analysed, in progress, failed, over the maximum, audio missing; the day's errors.
  A day with failed calls opens to **why they failed** (the provider's own sentence, counted per
  check, request ids removed) and, for an editing link, **Run the failed calls again** and a
  **Try again** per call — see 5.1.
* **Settings** — the checks (tone from the words, score, fact-check, summary, CRM form), the mode
  (**Economy**: the AI work at the provider's batch price, results within 24 h; **Now**: full price,
  minutes), CQ's **maximum calls a day** (a safety net against a sender that sends far more than
  meant; default 300), and how long the **audio** is kept (7 to 90 days, default 90 — the same
  number as the workspace's Bulk tab). Changes apply to calls that arrive from then on. Defaults:
  Economy, tone + score, 300, 90 days. Checks the workspace cannot run are refused on save (a
  fact-check needs a knowledge base, a score a rubric).
* **Rubric** — the scoring dimensions, their weights (total 100 %) and guidance. The measured
  dimensions (fact-check accuracy, the agent's courtesy) keep their name; only their weight
  changes. A change applies to calls scored from then on; old scorecards keep the version they
  were scored with (`config_version`). **Score a period again**: every scored call of the period,
  with the current rubric, from the stored transcripts (works after the audio is gone), one unit
  per call, one re-score at a time. A call that lacks a fact-check or a tone check ticked in
  Settings gets it first, one unit each, because the measured rows read them (calls analysed
  before the fact-check was ticked would otherwise keep a "not scored" fact-check row for ever);
  the summary and the CRM form are not run by a re-score.
* Every change (settings, rubric, re-score) is listed under Settings with the name from the link.

A view-only link shows the same tabs without the controls.

### 5.1 Failed calls, run again from CQ's side

The tenant delivered, but CQ could not analyse (the AI account had no credit, a provider was
down, a transcription failed). Nothing needs to be sent again: CQ still holds the recording
(up to the audio days) and the transcript.

* `GET /reports/retry?days=YYYY-MM-DD[,…]` (any link) — the plan: failed calls, how many can run
  again, what runs, the **units**, and why the rest cannot.
* `POST /reports/retry` (editing link) with `{"days": [...]}` (≤ 62) or `{"refs": [...]}` (≤ 200).
  Answers 201 `{calls, units, retryable, remaining, skipped, cannot, stopped}`, 200 with
  `calls: 0` when nothing started. At most 1,000 calls per press (`remaining` says how many
  are left). A plan limit stops the rest (`stopped` holds its sentence); a 429 when not one started.
* A call is **failed** when its newest file in an automatic run ended `error` (transcription), or
  `done` with a check in `error`. Only what failed or is missing of today's Settings runs
  (`intake._needs`, the same rule as a backfill); a transcription repeats only when there is no
  transcript. One unit per check, plus one when it transcribes again.
* **Cannot run again here** (`cannot`): `nothing_said` (silence, the same result again),
  `audio_gone` (no transcript and the file was deleted: send it again from the tenant's system
  as a backfill), `gone`, `nothing_to_run` (the failed check is no longer ticked).
* A retry is one new item in the run of the call's day (`_backfill_run`), on the same recording
  row, so the Runs counts follow it and History has no second row. It does not use up the day's
  maximum (the maximum counts distinct calls), and two presses cannot run a call twice (the
  newest item must still be the failed one, checked under the workspace's intake lock).
* The change log records `retry` with the name from the link.

## 6. Decided with the owner

2026-12-07/08 (first version):

* Supervisors and QA only (no operator access in v1); embedded in tenant projects only — no report
  tab on CQ's own workspace page.
* All of a call's metadata, CRM included, stored exactly as sent — the tenant decides what it sends.
* The nightly job sends yesterday's full day: metadata for all calls, audio for a sample (every
  Nth call per operator, and every operator at least once).

2026-12-08 (the owner: "everything through the embedded widget … only audios and metadata are
saved on IRAO's side"):

* The tenant keeps ONE setting, how many calls a day it picks, and a nightly sender with a fixed
  time. CQ asks for nothing in between (no "analyse this call" on demand); a failed night is fixed
  by `missing` the next night.
* The checks, the mode, the rubric, a daily maximum, the audio days, the run history and the
  report all live in the widget. The link says who may change them (`can_edit`), every change is
  logged with the person's name, and CQ's superadmin can open any workspace's widget.
* Results stay in CQ only (nothing is copied back to the tenant).
* **No audio is kept in CQ longer than 90 days** — any audio, not only these calls (bulk,
  workbench, API, text-to-speech). The Storage setting is 1-90 days, a workspace's audio days
  7-90; "keep forever" is gone, and audio already older than 90 days was deleted after the deploy
  (transcripts and results stay).
* A rubric change scores new calls only; an editor can re-score a period (one unit per call,
  plus one per missing fact-check or tone check).
