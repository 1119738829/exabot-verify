"""Base SheerID Verifier - Shared logic for all verification modules."""
import json
import logging
import random
from typing import Dict, List, Optional, Sequence, Tuple

import httpx

from utils.captcha_solver import CaptchaSolver
from utils.verification_progress import report

logger = logging.getLogger(__name__)


class SheerIDStepError(Exception):
    """A SheerID step failed, keeping the evidence needed to explain why.

    The HTTP status, ``errorIds``, ``currentStep`` and ``systemErrorMessage``
    of the response are stored so a failure can be reported (and logged)
    instead of being replaced by a generic message such as "Failed to obtain
    upload URL".
    """

    def __init__(
        self,
        message: str,
        *,
        step: str = "",
        http_status: Optional[int] = None,
        error_ids: Optional[Sequence[str]] = None,
        current_step: Optional[str] = None,
        system_error_message: Optional[str] = None,
        body_excerpt: str = "",
    ):
        super().__init__(message)
        self.step = step
        self.http_status = http_status
        self.error_ids = [str(error_id) for error_id in (error_ids or []) if error_id]
        self.current_step = current_step
        self.system_error_message = system_error_message
        self.body_excerpt = body_excerpt

    def to_dict(self) -> Dict:
        """Return a JSON-friendly description for logs and user messages."""
        return {
            "step": self.step,
            "http_status": self.http_status,
            "error_ids": self.error_ids,
            "current_step": self.current_step,
            "system_error_message": self.system_error_message,
            "body_excerpt": self.body_excerpt,
        }


class BaseSheerIDVerifier:
    """Base class for SheerID verification across all service modules."""

    # FileUploadDescriptor: fileSize has a documented minimum of 1 byte and a
    # maximum of 10 MB. MIME types below are the document types SheerID accepts
    # for document review.
    MAX_UPLOAD_BYTES = 10_000_000
    SUPPORTED_UPLOAD_MIME_TYPES = ("image/png", "image/jpeg", "application/pdf")

    def __init__(
        self,
        verification_id: Optional[str] = None,
        program_id: Optional[str] = None,
        base_url: str = "https://services.sheerid.com",
        my_sheerid_url: str = "https://my.sheerid.com",
        timeout: float = 30.0,
        captcha_solver: Optional[CaptchaSolver] = None,
    ):
        self.verification_id = verification_id
        self.program_id = program_id
        self.base_url = base_url
        self.my_sheerid_url = my_sheerid_url
        self.device_fingerprint = self._generate_device_fingerprint()
        self._http_client = httpx.Client(timeout=timeout)
        self.captcha_token: Optional[str] = None
        self.captcha_solver = captcha_solver
        self._closed = False
        # Whether the current token came from the user (manual) or a solver
        self._manual_captcha_token = False
        self._solve_attempted = False
        self._captcha_submission_started = False
        self._solver_state = {}
        # Updated from the actual SheerID response, never from the solver
        self._captcha_accepted_by_sheerid: Optional[bool] = None
        # Whether the most recent SheerID response rejected the CAPTCHA token.
        # A solver returning a token does not clear this: only SheerID accepting
        # the step does.
        self._captcha_rejected = False
        self._rejection_details = {}

    @property
    def http_client(self) -> httpx.Client:
        """Get the HTTP client, raising if closed."""
        if self._closed:
            raise RuntimeError("Verifier has been closed")
        return self._http_client

    def set_captcha_token(self, token: str) -> None:
        """Set the CAPTCHA token (hCaptcha / Turnstile) required by SheerID 2026 API."""
        self.captcha_token = token
        self._manual_captcha_token = True
        self._captcha_accepted_by_sheerid = None
        logger.info("CAPTCHA token set manually (length=%d)", len(token))

    def resolve_captcha_page_url(self, metadata: Optional[Dict] = None) -> str:
        """Return the page URL the solver should use for this verification.

        Turnstile/hCaptcha tokens are bound to the page that produced them.
        Solving against the generic ``https://services.sheerid.com/verify/``
        while submitting a different verification URL is a common reason for
        ``invalidCaptchaToken``, so prefer the page URL actually sent to
        SheerID (``metadata.refererUrl``) and fall back to the configured
        solver URL.
        """
        if isinstance(metadata, dict):
            referer = metadata.get("refererUrl")
            if not referer and isinstance(metadata.get("metadata"), dict):
                referer = metadata["metadata"].get("refererUrl")
            if isinstance(referer, str) and referer.strip():
                return referer.strip()
        configured = getattr(self.captcha_solver, "page_url", "") or ""
        return configured.strip()

    def _auto_solve_captcha(self, page_url: Optional[str] = None) -> bool:
        """Attempt to automatically solve CAPTCHA using configured solving service.

        Returns True if a token was obtained and set.
        """
        if not self.captcha_solver or not self.captcha_solver.is_enabled():
            logger.warning(
                "Automatic CAPTCHA solving not configured. "
                "Set CAPTCHA_SERVICE (capsolver/2captcha/anticaptcha/capmonster), "
                "the matching API key and SHEERID_CAPTCHA_SITEKEY in .env"
            )
            return False

        if self.captcha_token:
            # Token already available, skip auto-solve
            return True

        if self._solve_attempted:
            return False
        self._solve_attempted = True
        logger.info("Attempting automatic CAPTCHA solving...")
        token = self.captcha_solver.solve_hcaptcha(page_url=page_url)
        self._solver_state = dict(getattr(self.captcha_solver, "last_solve", {}) or {})
        if self._solver_state.get("create_requests"):
            logger.info(
                "CapSolver attempt: create_requests=%s task_id=%s status=%s reported_cost=%s",
                self._solver_state["create_requests"], self._solver_state.get("task_id") or "unknown",
                self._solver_state.get("status"), self._solver_state.get("cost") or "unknown",
            )
        if token:
            report("CAPTCHA provider returned a token. SheerID has not validated it.")
            self.captcha_token = token
            self._manual_captcha_token = False
            logger.info(
                "Automatic CAPTCHA solving returned a token (%s, task_type=%s) "
                "- this only means the solver produced a token, NOT that SheerID "
                "accepted it",
                getattr(self.captcha_solver, "service", "solver"),
                self._solver_state.get("task_type", "unknown"),
            )
            return True
        else:
            logger.error(
                "Automatic CAPTCHA solving failed (solver=%s, last_status=%s, "
                "error=%s)",
                getattr(self.captcha_solver, "service", "solver"),
                self._solver_state.get("status", "unknown"),
                self._solver_state.get("error") or "none",
            )
            return False

    def _prepare_captcha(self, metadata: Dict) -> Dict:
        """Obtain a CAPTCHA token for this request and return ``metadata`` unchanged.

        If no manual token is set, attempts automatic solving as fallback. The
        token is **not** stored in ``metadata``: SheerID's
        ``collectStudentPersonalInfo`` schema defines ``captchaToken`` as a
        top-level sibling of ``metadata``, so callers must merge the result of
        :meth:`_captcha_body_fields` into the request body.
        """
        self._require_open_attempt()
        if not self.captcha_token:
            self._auto_solve_captcha(self.resolve_captcha_page_url(metadata))
        return metadata

    def _captcha_body_fields(self) -> Dict:
        """Return the top-level request fields that carry the CAPTCHA token.

        SheerID expects ``{"captchaToken": "<token>", ...}`` next to
        ``metadata`` in the step body. Nesting it inside ``metadata`` makes the
        server ignore it and answer ``invalidCaptchaToken``.
        """
        self._require_open_attempt()
        if self.captcha_token:
            return {"captchaToken": self.captcha_token}
        if self._solve_attempted:
            raise ValueError(
                f"CAPTCHA provider returned no token ({self._solver_state.get('status', 'unknown')}); "
                "information was not submitted. No replacement task requested. Provider charges may apply."
            )
        logger.warning(
            "No CAPTCHA token available for this request; SheerID is "
            "expected to reject it (solver configured=%s)",
            bool(self.captcha_solver and self.captcha_solver.is_enabled()),
        )
        return {}

    # ------------------------------------------------------------------
    # Document upload (docUpload -> PUT uploadUrl -> POST submissionUrl)
    # ------------------------------------------------------------------

    def _step_url(self, step: str) -> str:
        """Return the canonical URL of one SheerID verification step."""
        return (
            f"{self.base_url}/rest/v2/verification/"
            f"{self.verification_id}/step/{step}"
        )

    def _resolve_returned_url(self, value: object, fallback_step: str) -> str:
        """Use a URL SheerID returned, exactly as documented.

        SheerID's API contract says returned URLs (``submissionUrl``,
        ``uploadUrl``) must be used unchanged. A relative path is joined to the
        API host; an absolute URL is only accepted when it belongs to SheerID,
        so a malformed response can never redirect credentials elsewhere.
        """
        if isinstance(value, str):
            candidate = value.strip()
            if candidate.startswith("/"):
                return f"{self.base_url}{candidate}"
            if candidate.startswith("https://"):
                host = candidate[len("https://"):].split("/", 1)[0].split(":", 1)[0].lower()
                if host == "sheerid.com" or host.endswith(".sheerid.com"):
                    return candidate
                logger.warning(
                    "Ignoring a returned URL outside SheerID (%s); using %s",
                    host,
                    fallback_step,
                )
        return self._step_url(fallback_step)

    @staticmethod
    def _body_excerpt(data: object, limit: int = 300) -> str:
        """Return a short, secret-free excerpt of a SheerID response body."""
        if isinstance(data, (dict, list)):
            text = json.dumps(data, ensure_ascii=False, sort_keys=True, default=str)
        else:
            text = str(data or "")
        return text[:limit]

    def _step_error(
        self,
        step_name: str,
        data: object,
        status: Optional[int],
        reason: str = "SheerID rejected the request",
    ) -> SheerIDStepError:
        """Build a descriptive error from a SheerID step response."""
        error_ids = self._error_ids(data)
        current_step = data.get("currentStep") if isinstance(data, dict) else None
        system_message = (
            data.get("systemErrorMessage") if isinstance(data, dict) else None
        )
        details = [
            f"HTTP {status}" if status is not None else "no HTTP status",
            f"currentStep={current_step or 'unknown'}",
            f"errorIds={', '.join(error_ids) or 'none'}",
        ]
        if system_message:
            details.append(f"systemErrorMessage={system_message}")
        return SheerIDStepError(
            f"{step_name}: {reason} ({'; '.join(details)})",
            step=step_name,
            http_status=status,
            error_ids=error_ids,
            current_step=current_step,
            system_error_message=system_message,
            body_excerpt=self._body_excerpt(data),
        )

    def _require_step_success(
        self, step_name: str, data: object, status: Optional[int]
    ) -> None:
        """Raise a descriptive error unless a step response reports success."""
        if not isinstance(data, dict):
            raise self._step_error(
                step_name, data, status, reason="SheerID returned a non-JSON response"
            )
        if status is None or not (200 <= status < 300):
            raise self._step_error(step_name, data, status)
        if self._error_ids(data) or data.get("currentStep") == "error":
            raise self._step_error(step_name, data, status)

    @staticmethod
    def detect_mime_type(content: bytes) -> Optional[str]:
        """Return the MIME type of the file bytes, or None when unrecognised."""
        if content.startswith(b"\x89PNG\r\n\x1a\n"):
            return "image/png"
        if content.startswith(b"\xff\xd8\xff"):
            return "image/jpeg"
        if content.startswith(b"%PDF"):
            return "application/pdf"
        return None

    def _document_descriptor(
        self, file_name: str, mime_type: str, content: bytes
    ) -> Dict:
        """Validate one file against SheerID's FileUploadDescriptor schema.

        ``fileName``, ``mimeType`` and ``fileSize`` are required, ``fileSize``
        must be between 1 byte and 10 MB, and the declared MIME type has to
        match the actual bytes: a mismatch is rejected by SheerID as a bad
        request before any upload happens.
        """
        if not isinstance(file_name, str) or not file_name.strip():
            raise ValueError("Document upload needs a non-empty file name")
        if "/" in file_name or "\\" in file_name:
            raise ValueError(
                f"Document file name must not contain a path: {file_name!r}"
            )
        if mime_type not in self.SUPPORTED_UPLOAD_MIME_TYPES:
            raise ValueError(
                f"Unsupported document MIME type {mime_type!r}; SheerID accepts "
                f"{', '.join(self.SUPPORTED_UPLOAD_MIME_TYPES)}"
            )
        if not isinstance(content, (bytes, bytearray)):
            raise ValueError("Document content must be bytes")
        size = len(content)
        if not 1 <= size <= self.MAX_UPLOAD_BYTES:
            raise ValueError(
                f"Document size {size} bytes is outside SheerID's accepted range "
                f"(1 - {self.MAX_UPLOAD_BYTES} bytes)"
            )
        detected = self.detect_mime_type(content)
        if detected and detected != mime_type:
            raise ValueError(
                f"Document {file_name!r} is {detected} but was declared as "
                f"{mime_type}; SheerID rejects the mismatch"
            )
        return {"fileName": file_name, "mimeType": mime_type, "fileSize": size}

    def _initiate_document_upload(
        self, files: Sequence[Dict], step_name: str = "Document upload"
    ) -> Tuple[List[Dict], str]:
        """Ask SheerID for one upload slot per file and validate the answer.

        Request body is ``{"files": [FileUploadDescriptor, ...]}``; the 200
        response carries a ``documents`` list with one entry per file (same
        order) and a ``submissionUrl``. Every one of those is checked here so
        an incomplete response fails with its actual reason instead of a
        generic "Failed to obtain upload URL".
        """
        body = {"files": list(files)}
        report("Requesting document upload slots from SheerID.")
        data, status = self._request("POST", self._step_url("docUpload"), body)
        self._require_step_success(step_name, data, status)

        documents = data.get("documents")
        if not isinstance(documents, list) or not documents:
            raise self._step_error(
                step_name,
                data,
                status,
                reason="response contains no documents list, so there is no upload URL",
            )
        if len(documents) != len(files):
            raise self._step_error(
                step_name,
                data,
                status,
                reason=(
                    f"response lists {len(documents)} document(s) for "
                    f"{len(files)} submitted file(s)"
                ),
            )

        for index, document in enumerate(documents):
            if not isinstance(document, dict):
                raise self._step_error(
                    step_name,
                    data,
                    status,
                    reason=f"document {index + 1} is not an object",
                )
            document_errors = document.get("errors") or []
            if document_errors:
                raise SheerIDStepError(
                    f"{step_name}: SheerID reported an error for document "
                    f"{index + 1} ({self._body_excerpt(document_errors)})",
                    step=step_name,
                    http_status=status,
                    error_ids=self._error_ids(data),
                    current_step=data.get("currentStep"),
                    body_excerpt=self._body_excerpt(document),
                )
            upload_url = document.get("uploadUrl")
            if not isinstance(upload_url, str) or not upload_url.startswith("https://"):
                raise self._step_error(
                    step_name,
                    data,
                    status,
                    reason=(
                        f"document {index + 1} has no usable uploadUrl "
                        f"(status={document.get('status')})"
                    ),
                )
            returned_mime = document.get("mimeType")
            if returned_mime and returned_mime != files[index]["mimeType"]:
                raise self._step_error(
                    step_name,
                    data,
                    status,
                    reason=(
                        f"SheerID registered {returned_mime} for document "
                        f"{index + 1} but {files[index]['mimeType']} was described"
                    ),
                )
            returned_size = document.get("fileSize")
            if isinstance(returned_size, int) and returned_size != files[index]["fileSize"]:
                raise self._step_error(
                    step_name,
                    data,
                    status,
                    reason=(
                        f"SheerID registered {returned_size} bytes for document "
                        f"{index + 1} but {files[index]['fileSize']} bytes were described"
                    ),
                )

        submission_url = self._resolve_returned_url(
            data.get("submissionUrl"), "completeDocUpload"
        )
        logger.info(
            "SheerID returned %d upload slot(s); submission URL resolved",
            len(documents),
        )
        return documents, submission_url

    def _upload_documents(
        self,
        documents: Sequence[Dict],
        contents: Sequence[bytes],
        step_name: str = "Document upload",
    ) -> None:
        """PUT every local file to its own pre-signed upload URL."""
        total = len(contents)
        for index, (document, content) in enumerate(zip(documents, contents), start=1):
            report(f"Uploading document {index}/{total} to SheerID storage.")
            mime_type = document.get("mimeType") or "application/octet-stream"
            if not self._upload_to_s3(document["uploadUrl"], content, mime_type):
                status = getattr(self, "_last_upload_status", None)
                raise SheerIDStepError(
                    f"{step_name}: upload of document {index}/{total} failed "
                    f"(HTTP {status if status is not None else 'unknown'})",
                    step=step_name,
                    http_status=status,
                )
            logger.info("Document %d/%d uploaded", index, total)
        report("Documents uploaded; waiting for SheerID to accept the submission.")

    def _complete_document_upload(
        self, submission_url: Optional[str] = None, step_name: str = "Document submission"
    ) -> Dict:
        """Tell SheerID the uploads are finished, using its own submission URL."""
        url = submission_url or self._step_url("completeDocUpload")
        report("Finalizing the document submission with SheerID.")
        data, status = self._request("POST", url)
        self._require_step_success(step_name, data, status)
        if data.get("currentStep") not in ("pending", "success"):
            raise self._step_error(
                step_name,
                data,
                status,
                reason="SheerID did not confirm the submission (unexpected currentStep)",
            )
        return data

    def _cancel_email_loop(self) -> Dict:
        """Skip SheerID's email loop so the flow can continue to docUpload.

        The email loop waits for a code sent to the address submitted earlier;
        the documented DELETE cancels it and moves the verification to the
        ``docUpload`` step.
        """
        report("SheerID is waiting for an email code; asking it to move on.")
        data, status = self._request("DELETE", self._step_url("emailLoop"))
        self._require_step_success("Email loop skip", data, status)
        return data

    def _advance_to_document_upload(
        self, current_step: Optional[str], error_ids: Optional[Sequence[str]] = None
    ) -> str:
        """Return the step to use for the upload, refusing an invalid one.

        Sending ``docUpload`` while the verification sits on another step (for
        example ``emailLoop``) is a bad request, so the step is checked first
        and the email loop is cancelled through its documented endpoint.
        """
        if current_step == "emailLoop":
            data = self._cancel_email_loop()
            current_step = data.get("currentStep") or "docUpload"
            logger.info("Email loop skipped; verification is at %s", current_step)
        if not current_step:
            return "docUpload"
        if current_step not in ("docUpload", "pending", "success"):
            reported_errors = ", ".join(error_ids or []) or "none"
            raise SheerIDStepError(
                f"Document upload was not attempted: SheerID is at "
                f"'{current_step}', not 'docUpload' (errorIds: {reported_errors})",
                step="Document upload",
                error_ids=error_ids,
                current_step=current_step,
            )
        return current_step

    def describe_captcha_state(self) -> Dict:
        """Return a secret-free snapshot of the CAPTCHA state for logging."""
        solver_state = self._solver_state
        return {
            "token_present": bool(self.captcha_token),
            "token_source": (
                "manual"
                if self._manual_captcha_token
                else "solver"
                if self.captcha_token
                else "none"
            ),
            "solver_configured": bool(
                self.captcha_solver and self.captcha_solver.is_enabled()
            ),
            "solver_service": getattr(self.captcha_solver, "service", ""),
            "solver_page_url": getattr(self.captcha_solver, "page_url", ""),
            "solver_page_action": getattr(self.captcha_solver, "page_action", ""),
            "solver_last_status": solver_state.get("status", "idle"),
            "solver_last_task_type": solver_state.get("task_type", ""),
            "solver_last_provider_status": solver_state.get("provider_status", ""),
            "solver_last_error": solver_state.get("error", ""),
            "captcha_rejected": self._captcha_rejected,
            "captcha_accepted_by_sheerid": self._captcha_accepted_by_sheerid,
            "retry_used": False,
            "provider_reported_cost": solver_state.get("cost"),
            "capsolver_create_requests": solver_state.get("create_requests", 0),
        }

    def close(self) -> None:
        """Close the verifier and release resources."""
        if not self._closed:
            try:
                self._http_client.close()
            except Exception:
                pass
            self._closed = True

    def __enter__(self):
        """Context manager entry."""
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        """Context manager exit - ensures resources are cleaned up."""
        self.close()

    def __del__(self):
        """Destructor - best effort cleanup."""
        try:
            self.close()
        except Exception:
            pass

    @staticmethod
    def _generate_device_fingerprint() -> str:
        """Generate a random 32-char hex device fingerprint."""
        chars = "0123456789abcdef"
        return "".join(random.choice(chars) for _ in range(32))

    @staticmethod
    def parse_verification_id(url: str) -> Optional[str]:
        """Extract verificationId from a SheerID URL."""
        import re

        match = re.search(r"verificationId=([a-f0-9]+)", url, re.IGNORECASE)
        if match:
            return match.group(1)
        return None

    @staticmethod
    def _error_ids(data: object) -> list:
        """Return the ``errorIds`` of a SheerID response as a list.

        SheerID does not always set ``currentStep`` to ``"error"`` when a step
        is rejected. The observed CAPTCHA failure keeps
        ``currentStep: "collectStudentPersonalInfo"`` and reports the problem
        only through ``errorIds: ["invalidCaptchaToken"]``. Callers must
        therefore look at ``errorIds`` first, not at ``currentStep``.
        """
        if not isinstance(data, dict):
            return []
        error_ids = data.get("errorIds") or []
        if isinstance(error_ids, str):
            error_ids = [error_ids]
        if not isinstance(error_ids, (list, tuple)):
            return []
        return [str(error_id) for error_id in error_ids if error_id]

    @staticmethod
    def _is_captcha_error(data: object) -> bool:
        """Return True when a SheerID response reports a rejected CAPTCHA token.

        Detection is based on ``errorIds`` (case-insensitive) so it works for
        both response shapes SheerID uses: ``currentStep == "error"`` and the
        step-local rejection where ``currentStep`` is still the submitted step.
        """
        return any(
            "captcha" in error_id.lower()
            for error_id in BaseSheerIDVerifier._error_ids(data)
        )

    def _log_captcha_rejection(self, data: object) -> None:
        """Log a SheerID CAPTCHA rejection with solver state (no secrets)."""
        state = self.describe_captcha_state()
        logger.error(
            "SheerID rejected the CAPTCHA token (errors=%s, currentStep=%s, "
            "token_source=%s, solver=%s, solver_status=%s, task_type=%s)",
            ",".join(self._error_ids(data)) or "unknown",
            data.get("currentStep") if isinstance(data, dict) else "?",
            state["token_source"],
            state["solver_service"] or "(none)",
            state["solver_last_status"] or "unknown",
            state["solver_last_task_type"] or "unknown",
        )

    def _require_open_attempt(self) -> None:
        if self._captcha_rejected:
            raise ValueError("Attempt stopped after SheerID rejected the CAPTCHA submission.")

    def _request(
        self,
        method: str,
        url: str,
        body: Optional[Dict] = None,
        timeout: Optional[float] = None,
    ) -> Tuple[object, int]:
        """Submit once. A rejection is authoritative, not a reason to spend again."""
        self._require_open_attempt()
        payload = body if isinstance(body, dict) else None
        metadata = payload.get("metadata") if payload else None
        carries_token = bool(payload and payload.get("captchaToken"))
        if carries_token:
            if self._captcha_submission_started:
                raise ValueError("This attempt already submitted a CAPTCHA token; not resubmitting.")
            # Mark before I/O: a timeout may happen after the server received it.
            self._captcha_submission_started = True
        if isinstance(metadata, dict) or carries_token:
            stage = "Submitting information to SheerID"
        elif url.endswith("/step/completeDocUpload"):
            stage = "Finalizing the document submission with SheerID"
        elif url.endswith("/step/docUpload"):
            stage = "Requesting document upload details from SheerID"
        elif method == "GET":
            stage = "Checking the review status with SheerID"
        else:
            stage = "Contacting SheerID"
        report(f"{stage}; waiting for its response.")
        try:
            data, status = self._send_request(method, url, body, timeout)
        except httpx.RequestError as exc:
            raise RuntimeError(f"{stage}: no confirmed response ({type(exc).__name__})") from exc
        self._captcha_rejected = self._is_captcha_error(data)
        if self._captcha_rejected:
            self._captcha_accepted_by_sheerid = False
            self._rejection_details = {
                "http_status": status,
                "token_submitted": carries_token,
                "current_step": data.get("currentStep"),
                "error_ids": self._error_ids(data),
            }
            self._log_captcha_rejection(data)
        elif (
            200 <= status < 300
            and isinstance(data, dict)
            and data.get("currentStep") in ("sso", "docUpload", "pending", "success")
            and not self._error_ids(data)
            and carries_token
        ):
            # No error at all on a request that carried a token.
            self._captcha_accepted_by_sheerid = True

        return data, status

    def _finish_submission(self, url: str) -> Dict:
        """An upload alone does not prove the service accepted the submission."""
        return self._complete_document_upload(url)

    def _submission_result(self, data: Dict) -> Dict:
        """Build the result of a validated completeDocUpload response."""
        pending = data["currentStep"] == "pending"
        return {
            "success": True,  # submission succeeded; `pending` distinguishes review
            "pending": pending,
            "message": "Document submitted, awaiting review" if pending else "Verification approved",
            "verification_id": self.verification_id,
            "redirect_url": data.get("redirectUrl"),
            "status": data,
        }

    def _send_request(
        self,
        method: str,
        url: str,
        body: Optional[Dict] = None,
        timeout: Optional[float] = None,
    ) -> Tuple[object, int]:
        """Perform the raw HTTP request and decode the JSON payload."""
        headers = {"Content-Type": "application/json"}
        try:
            response = self.http_client.request(
                method=method,
                url=url,
                json=body,
                headers=headers,
                timeout=timeout or 30.0,
            )
            try:
                data = response.json()
            except Exception:
                data = response.text
            return data, response.status_code
        except Exception as e:
            logger.error("SheerID request failed: %s", e)
            raise

    def _upload_to_s3(self, upload_url: str, content: bytes, mime_type: str) -> bool:
        """Upload file bytes to a pre-signed upload URL.

        SheerID's contract: PUT the raw bytes to the returned ``uploadUrl`` and
        set ``Content-Type`` to the MIME type the document was registered with.
        """
        self._require_open_attempt()
        report("Uploading the document; verification has not been approved.")
        self._last_upload_status = None
        try:
            headers = {
                "Content-Type": mime_type,
                "Content-Length": str(len(content)),
            }
            response = self.http_client.put(
                upload_url, content=content, headers=headers, timeout=60.0
            )
            self._last_upload_status = response.status_code
            if not 200 <= response.status_code < 300:
                logger.error(
                    "Document storage rejected the upload: HTTP %s",
                    response.status_code,
                )
            return 200 <= response.status_code < 300
        except Exception as e:
            logger.error("S3 upload failed: %s", e)
            return False

    def _verification_failure(self, error: object) -> Dict:
        """Build a failure result that separates solver and SheerID outcomes.

        A solver can return a token while SheerID still answers
        ``invalidCaptchaToken``. The result exposes both stages so handlers and
        logs do not present "solver returned a token" as "verification passed".
        """
        message = str(error)
        captcha_rejected = self._captcha_rejected
        result = {
            "success": False,
            "message": message,
            "verification_id": self.verification_id,
            "captcha_state": self.describe_captcha_state(),
            "captcha_rejected": captcha_rejected,
            "rejection_details": self._rejection_details if captcha_rejected else {},
        }
        if isinstance(error, SheerIDStepError):
            result["step_error"] = error.to_dict()
        return result

    def _check_step_error(self, data: object, step_name: str) -> None:
        """Raise if a SheerID step response contains an error.

        SheerID may reject a step while leaving ``currentStep`` set to the
        submitted step (for example ``collectStudentPersonalInfo`` with
        ``errorIds: ["invalidCaptchaToken"]``), so the presence of
        ``errorIds`` is authoritative.
        """
        error_ids = self._error_ids(data)
        if isinstance(data, dict) and (
            data.get("currentStep") == "error" or error_ids
        ):
            msg = ", ".join(error_ids) if error_ids else "Unknown error"
            system_message = data.get("systemErrorMessage")
            error = SheerIDStepError(
                f"{step_name} error: {msg}"
                + (f" ({system_message})" if system_message else ""),
                step=step_name,
                error_ids=error_ids,
                current_step=data.get("currentStep"),
                system_error_message=system_message,
                body_excerpt=self._body_excerpt(data),
            )
            raise error

    def fetch_verification_status(self, verification_id: str) -> Tuple[object, int]:
        """Fetch current verification status from my.sheerid.com."""
        return self._request(
            "GET",
            f"{self.my_sheerid_url}/rest/v2/verification/{verification_id}",
        )

    @staticmethod
    def extract_reward_code(status_data: object) -> Optional[str]:
        """Extract reward code from verification status response."""
        if not isinstance(status_data, dict):
            return None
        return status_data.get("rewardCode") or (
            status_data.get("rewardData") or {}
        ).get("rewardCode")
