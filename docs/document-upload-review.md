# docUpload review: why "Failed to obtain upload URL" hid a real HTTP 400

This note records the diagnosis and the fix for the `docUpload` failure that
appeared after the CAPTCHA token fix (PR #6). No live SheerID or solver request
was made while producing it; everything below comes from the repository code and
the published SheerID API specification
(`https://services.sheerid.com/rest/v2/swagger.yaml`, schema
`InitiateDocumentUploadRequest` / `FileUploadDescriptor`).

## Reported symptom

```
collectStudentPersonalInfo: HTTP 200
emailLoop: Step completed
docUpload: HTTP 400
Bot error: Failed to obtain upload URL
```

## Code that produced it (before this change)

| Place | What it did |
| --- | --- |
| `one/sheerid_verifier.py` step 4 (same block in `spotify`, `youtube`, `military`, `k12`, `Boltnew`) | Called `POST /step/docUpload` unconditionally after the SSO skip, without checking which step SheerID had actually reached. |
| same block | `if not step4_data.get("documents"): raise Exception("Failed to obtain upload URL")` — the HTTP status and response body were discarded. |
| same block | Read `documents[0]["uploadUrl"]` directly, assuming the response shape. |
| same block | POSTed to a hard-coded `/step/completeDocUpload` instead of the `submissionUrl` SheerID returned. |

The log line `emailLoop` is the important clue: SheerID moved the verification
to its email loop, and the bot has no handler for that step. It then sent
`docUpload` while SheerID was still waiting at `emailLoop`, which the API
rejects with a 400 bad request. Because the code only looked at
`step4_data.get("documents")`, the real `errorIds` never reached the log or the
Telegram message, and the user saw a generic sentence.

## Expected response vs. what the code handled

Documented `POST /rest/v2/verification/{id}/step/docUpload`
request body (`InitiateDocumentUploadRequest`):

```json
{ "files": [ { "fileName": "foo.png", "mimeType": "image/png", "fileSize": 1111 } ] }
```

`fileName`, `mimeType` and `fileSize` are all required, and `fileSize` is
documented with a minimum of 1 byte and a maximum of 10 MB.

Documented 200 response (`VerificationResponse`):

```json
{
  "verificationId": "...",
  "currentStep": "docUpload",
  "submissionUrl": "/rest/v2/verification/.../step/completeDocUpload",
  "errorIds": [],
  "documents": [
    {
      "documentId": "...",
      "status": "PENDING",
      "mimeType": "image/png",
      "fileSize": 1111,
      "uploadUrl": "https://upload.example.com/...",
      "errors": []
    }
  ]
}
```

A 400 body uses the same envelope and reports the reason in `errorIds` (for
example `invalidRequest`, `invalidNumberOfFiles`, `invalidFileSizeMax`) plus
`systemErrorMessage`; a per-document problem appears in `documents[].errors`.
The old code handled none of these fields: it assumed `documents` exists, that
its first entry has an `uploadUrl`, and ignored everything else.

## What the fix does

`utils/sheerid_base.py`

* `SheerIDStepError` keeps `http_status`, `errorIds`, `currentStep`,
  `systemErrorMessage` and a short body excerpt; `_verification_failure` puts
  them in the result so the handler can show them.
* `_require_step_success` accepts a step response only for 2xx, an empty
  `errorIds` and a `currentStep` other than `error`; anything else raises the
  descriptive error instead of a generic sentence.
* `_document_descriptor` validates `fileName` (no path), `mimeType` (PNG, JPEG
  or PDF) and `fileSize` (1 byte – 10 MB), and checks the declared MIME type
  against the actual bytes.
* `_initiate_document_upload` sends exactly `{"files": [...]}`, then validates
  the response: `documents` must be a non-empty list with one entry per file,
  each entry must have no `errors`, a usable `https://` `uploadUrl`, and the
  MIME type and size SheerID registered must match what was described.
* `_upload_documents` PUTs each file to its own `uploadUrl` with the MIME type
  SheerID registered and reports a failure with the storage HTTP status.
* `_complete_document_upload` POSTs to the `submissionUrl` from the response
  (relative paths are joined to the API host; URLs outside `sheerid.com` are
  ignored) and requires `currentStep` to become `pending` or `success`.
* `_advance_to_document_upload` checks the step before uploading: on
  `emailLoop` it uses the documented `DELETE /step/emailLoop` ("cancel an
  ongoing email loop verification — will move the verification to the
  docUpload step"), and on any other waiting step (for example `smsLoop`) it
  fails with the actual step name instead of spending on a rejected request.

All six platforms now share that flow: `one`, `k12`, `spotify`, `youtube`,
`military` and `Boltnew`.

## User-visible changes

* Failures now name the step, the HTTP status, `currentStep` and `errorIds`
  (`handlers/verify_commands.py`, `_step_failure_message`) instead of
  "Failed to obtain upload URL".
* Progress messages are published for each part of the document step, and
  `run_with_progress` sends a heartbeat every 20 seconds while SheerID is slow,
  so the status message cannot sit on a stale stage indefinitely.
* Credits, refunds, the six platforms and the existing flow are unchanged: a
  failure still refunds one verification credit, and no request is retried.

## Verification and limits

* `python -m unittest discover -s tests -t .` → 417 tests pass, including the
  new `tests/test_document_upload.py` (request shape, error surfacing, doc
  errors, MIME/size validation, `emailLoop` cancel, `submissionUrl` handling)
  and the updated end-to-end flow tests.
* Everything is mocked: no live SheerID call, no upload and no solver task was
  performed. The `emailLoop` hypothesis is the documented behaviour and matches
  the log order, but the real 400 body was never captured — the next live run
  will now display `errorIds` and `systemErrorMessage` if it fails again.
