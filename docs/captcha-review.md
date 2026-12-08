# CAPTCHA rejection and provider spending review

## What the incident establishes

The failing operation is the personal-information submission, not `getTaskResult`. HTTP 400 with `errorIds: ["invalidCaptchaToken"]` is an explicit rejection even though `currentStep` still says `collectStudentPersonalInfo`. A provider returning a token, an accepted submission, a pending review, and an approved verification are four different outcomes.

All six platform verifiers use the same injection path. The manual argument is passed unchanged to `set_captcha_token`; otherwise the configured solver is called. Both paths put their result in the top-level request field `captchaToken`. In particular the manual path does not independently validate the project's request format. The old instructions to copy a value from an already submitted browser request also risked reusing a consumed token. Those instructions have been removed from command help and the README.

There is **no reason code more specific than `invalidCaptchaToken` in the supplied evidence**. It cannot distinguish an unsupported integration, an invalid/consumed challenge, configuration for the wrong program, or a service-side problem. It does not establish an outage or a defect in CapSolver. `config.py` and `utils/platforms.py` configure the client; the per-platform readiness check tests for a supported service and presence of settings, not validity at the target. The page used by the existing solver path can come from request metadata rather than the configured fallback. No challenge settings, token fields, headers or provider task parameters were changed based on guesses.

**Documentation and confirmation:** the reference points are the [SheerID developer portal](https://developer.sheerid.com/) and the CapSolver [createTask](https://docs.capsolver.com/en/guide/api-createtask/) and [getTaskResult](https://docs.capsolver.com/en/guide/api-gettaskresult/) references. The sandbox could not resolve the documentation hosts. The mocked create/poll contract verifies client behavior, **not** that SheerID supports this submission format for a particular program. For a definitive diagnosis, use the program owner's approved hosted flow in their sandbox and ask SheerID support to correlate the program, verification ID, timestamp, HTTP status, step and error IDs with its validation trace. Do not send tokens, documents, API keys or raw personal-information payloads. Do not run paid solves to test theories.

## Confirmed project defects and changes

| Path | Before | Now (per command invocation) |
|---|---|---|
| Automatic | Initial solve, then up to one additional solve and resubmission on a CAPTCHA error. Even a failed initial solve could result in a tokenless request followed by another purchase. | At most one `createTask` request. Failure to obtain a token from an attempted solve stops before the personal-information POST. A target rejection stops the attempt. |
| Manual | A rejected manual submission could trigger a paid replacement if a solver was configured. | Zero solver tasks, no resubmission. |
| Provider polling | Bounded retries of transient status-read failures for an existing task. | Unchanged: polls use the existing task ID, not `createTask`. An ambiguous create response is not retried. |
| Attribution | Cached solver `last_solve` was shared, so a manual or concurrent attempt could appear to have produced another attempt's token. Errors containing the word “captcha” could be reported as target rejections. | Solver diagnostics are local to the execution context and snapshotted on the verifier. Structured target errors are distinguished from provider failures. |
| Submission outcome | Platform verifiers could report submission on an unchecked `completeDocUpload` response. Pending submissions could be recorded as successes. | Final submission needs a 2xx, no step error, and `pending` or `success`. New pending history entries say `pending`; only confirmed approval is called approval. |

The attempt log records the CapSolver create **request count** (not a claim it was received), returned task ID if any, solve status, and numeric reported cost when available. Absent cost is **unknown**, not zero. There is no balance-delta estimate across users. The bot cannot reverse provider charges: even the first task can cost money, and a new explicit command is a new attempt, not covered by the previous attempt's limit. The provider's billing record is authoritative.

## Progress and compatibility

The handler creates one status message before acquiring a verification slot. The worker emits events at actual I/O boundaries. For CapSolver: submit one task → receive task ID and wait on it → token received, not validated → send information to SheerID and await the response. Manual submissions skip the solver events. Connecting/submitting and waiting for the HTTP response are described together where there is only one blocking call; there is no simulated timer. Edits run in order on the Telegram event loop and finish before the final message. An edit failure does not change the verification or accounting result.

No schema changes, database migrations, edits to existing history or user balances, or `.env` changes are needed. Normal command deductions, refunds of **bot credits**, and recording new verification attempts still occur. No production database, Telegram account, solver or verification endpoint was used to test these changes.

## Files and checks

- `utils/captcha_solver.py`, `utils/sheerid_base.py`: attempt state, spend limit, reporting and submission checks.
- `utils/verification_progress.py`, `handlers/verify_commands.py`, `utils/messages.py`: worker-to-chat progress, outcomes and guidance.
- `sheerid_verifier.py` in `one`, `k12`, `spotify`, `Boltnew`, `youtube`, `military`: checked finalization.
- `scripts/captcha_diagnose.py`, `README.md`, this report: offline diagnosis and updated behavior.
- `tests/test_captcha_retry.py`, `tests/test_captcha_diagnostics.py`, `tests/test_verify_handlers.py`, `tests/test_verification_progress.py`: regression coverage.

In a provisioned checkout, run `python -m unittest discover -s tests -t .` (or `pytest`). The dependency install failed here and PyPI was unreachable. The dependency-free progress tests passed normally. A focused run of 98 tests passed using local stand-ins for unavailable dependency imports and mock transports. This exercises both rejection paths, ambiguous network outcomes, cost isolation, task counts, progress ordering, and submission/approval distinctions. It is **not a full integration-suite pass**. Run the ordinary suite in CI before deployment.
