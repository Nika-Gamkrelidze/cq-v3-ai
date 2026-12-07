# Call reports — metadata in, an embedded report out

For a tenant project (first: IRAO) that sends calls to CQ bulk analysis and wants a report page
inside its own application. Decided with the owner on 2026-12-07/08 (see the end).

Base URL: `https://ai.communiq.ge/api`. Every request below is made by the tenant's **server**
with the workspace API key in `X-API-Key`. The key never reaches a browser.

## 1. Send call metadata — `POST /v1/calls/meta`

One call per object, up to **1,000** per request. Send it for **every** call of the day — also the
ones CQ will not analyse — so the report can say "12 of 300 calls analysed".

```json
{"calls": [
  {"external_ref": "1733563200.1042",
   "operator_id": "1042", "operator_name": "Nino B.",
   "queue": "500", "queue_name": "Claims",
   "direction": "in",
   "call_started_at": "2026-12-07T10:15:00+04:00",
   "duration_s": 245,
   "fields": {"crm_reason": "Claim status", "policy_type": "Auto", "resolved": true,
              "notes": "Customer asked about the documents…"}}
]}
```

| Field | | |
|---|---|---|
| `external_ref` | **required** | The tenant's id of the call — the SAME value sent as `external_ref` with the call's audio file (§2). Up to 200 characters. |
| `operator_id`, `operator_name` | optional | The agent. `operator_id` is what the report groups by. |
| `queue`, `queue_name` | optional | The queue / line. |
| `direction` | optional | `in` or `out`. |
| `call_started_at` | optional | ISO 8601. Without a time zone it is read as Tbilisi time. The report's dates use it. |
| `duration_s` | optional | Whole seconds. |
| `fields` | optional | **Anything else**: CRM fields, outcome, tags… Any JSON object, up to 32 KB per call, stored **exactly as sent**. Any other top-level key is put in `fields` too. |

**Update rules.** Sending the same `external_ref` again updates it: a standard field that is sent
replaces the stored one; `fields` is merged key by key (`null` deletes a key). So metadata can be
sent before or after the audio, and corrected later. Re-sending the whole day is safe.

**Answer** (`200`, also when some calls were refused):

```json
{"received": 1000, "stored": 999,
 "errors": [{"index": 17, "external_ref": "x", "error": "direction must be in or out"}]}
```

## 2. Metadata with an uploaded file

`POST /v1/bulk/{run_id}/files` (bulk analysis, `docs/BULK_ANALYSIS.md`) also takes a form field
**`meta`**: the same object as above as a JSON string, without `external_ref` (the file's own
`external_ref` is used). It is stored the same way and linked to the recording. A file sent without
`meta` is still linked to metadata sent with §1 under the same `external_ref`.

## 3. Show the report — `POST /v1/reports/links`

The tenant's server asks for a link each time the report page is opened:

```json
{"parent_origin": "https://newirao.communiq.ge", "lang": "ka", "theme": "light",
 "weak_below": 70, "user": "admin-ika"}
```

| Field | | |
|---|---|---|
| `parent_origin` | recommended | The origin of the page that will contain the iframe (scheme + host [+ port]). The report refuses to open inside any other site. |
| `lang` | optional | `ka` (default), `en`, `ru`. |
| `theme` | optional | `light` (default) or `dark`. |
| `weak_below` | optional | A call scoring below this is a "weak call" (default 70, 1-100). |
| `user` | optional | Who opens it, for CQ's log only (no personal data needed; a username is enough). |

Answer:

```json
{"url": "https://ai.communiq.ge/embed/report#t=…", "expires_in": 60}
```

Put `url` in an iframe straight away. **It works once, within 60 seconds**; the report then keeps
its own read-only session for about an hour while it is open. Ask for a new link on every page
load; never store or reuse one.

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

## 4. What the report shows

* **Overview** for the chosen dates: calls, calls analysed, average score, weak calls, the agents'
  tone, fact-check accuracy (when the workspace runs it).
* **Operators** and **Queues**: calls, analysed, average score, weak calls, the average of every
  scoring dimension, and the change against the previous period of the same length.
* **Group by any field**: every metadata field with up to 50 different values (for example a CRM
  reason) can group or filter the report. Long free text is shown only on the call.
* **Trend**: analysed calls and the average score per day.
* **Calls**: the analysed calls with filters (dates, operator, queue, direction, a field, weak
  only); opening one shows its metadata, transcript, scorecard, tone and audio (audio is kept 90
  days by default; the call stays in the report after that).
* **CSV** download of every table.

Read-only. Dates are the calls' own start times in Tbilisi time.

## 5. Decided with the owner

* Supervisors and QA only (no operator access in v1); embedded in tenant projects only.
* All of a call's metadata, CRM included, stored exactly as sent — the tenant decides what it sends.
* The nightly job sends yesterday's full day: metadata for all calls, audio for a sample (every
  Nth call per operator, and every operator at least once).
* Audio of bulk-analysed calls is kept 90 days (a workspace setting); results are kept.
