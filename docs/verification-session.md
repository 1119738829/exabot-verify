# Verification session: why the bot sent a step SheerID had already closed

This note records the diagnosis and the fix for:

```
❌ Verification failed: Step 2 failed (status 400):
currentStep: 'error', errorIds: ['invalidStep'],
systemErrorMessage: "Verification with id '6b17eb…' can not perform step 'COLLECT_STUDENT_PERSONAL_INFO'"
```

## What the response shows

The failing request was `POST /rest/v2/verification/6b17eb…/step/collectStudentPersonalInfo`
and SheerID answered with the verification itself:

| Field | Value | Meaning |
| --- | --- | --- |
| `currentStep` | `error` | the verification is closed; no step can be performed on it |
| `errorIds` | `invalidStep` | the step does not match the verification's state |
| `created` / `updated` | `1796729667962` / `1796760548857` | the verification was created **8 h 34 min** before the attempt |

So this was not a bad request body and not a CAPTCHA problem: the `verificationId`
taken from the user's link belonged to a verification that had already failed
earlier and was hours old. Any further step on it is rejected forever with
`invalidStep`.

## Root cause in the code

`handlers/verify_commands.py` did:

```python
verification_id = parse_func(url)      # id copied from the user's link
with verifier_class(verification_id) as verifier:  # reused as-is
```

and every platform verifier then posted its step straight away:

```python
step2_data, step2_status = self._request(
    "POST", f"{...}/{self.verification_id}/step/collectStudentPersonalInfo", step2_body
)
```

Nothing read `currentStep` first and nothing checked the verification's age, so
the bot kept pushing steps into a dead session. The `emailLoop`/`docUpload` fix
of the previous release only helped when the session was still alive.

## Fix

1. **The real step is read before anything is sent.** `BaseSheerIDVerifier._verification_state()`
   performs `GET /rest/v2/verification/{id}` and the flow follows the
   `currentStep` SheerID reports, never the one the link implies.
2. **A dead or expired session is replaced, not reused.** `submit_collect_step()`
   uses `_unusable_session_reason()` and starts a fresh verification when the
   verification is unknown (404), already `currentStep: error`, or older than
   `MAX_VERIFICATION_AGE_SECONDS` (30 minutes). The fresh verification is created
   with the documented program-level endpoint
   `POST /verification/program/{programId}/step/{collectStep}`, which SheerID
   describes as equivalent to creating a verification and submitting that step.
   The new `verificationId` replaces the old one, is stored in the history and is
   shown to the user.
3. **A step SheerID is not expecting is never posted.** If the verification sits
   on another step (for example `smsLoop`), the request is refused with the step,
   HTTP status and `errorIds` instead of producing `invalidStep`.
4. **`docUpload` re-reads the step** (`_advance_to_document_upload`) and also
   skips `sso`/`emailLoop` through their documented endpoints, so the upload can
   never be sent to a verification that is not on `docUpload`.
5. **The military flow checks the session before its first step**
   (`collectMilitaryStatus`), and starts a fresh verification through
   `collectInactiveMilitaryPersonalInfo` when the link is dead.
6. **The API's own token rule is respected.** Because the state is read first,
   the CAPTCHA token is still submitted exactly once per attempt; no accidental
   resubmission and no paid retry was added.

## User-visible result

- success: "document submitted, awaiting review" (or approved) plus the
  verification ID that was actually used, and a note when a new verification had
  to be started;
- failure: the exact step, HTTP status, `currentStep`, `errorIds` and
  `systemErrorMessage`, plus a clear instruction when SheerID has closed the
  link (get a new one) — with the credit refunded as before.

## Tests

`tests/test_document_upload.py::VerificationSessionTests` covers:

- an errored verification is replaced through the program-level endpoint;
- a verification created three hours ago is treated as expired;
- a recent verification on the same step is submitted directly (no replacement);
- a 404 verification is replaced;
- an unexpected step (`smsLoop`) is refused instead of posted;
- a verification already past the info step is not submitted again.

Full suite: 423 tests pass; all SheerID calls are mocked.
