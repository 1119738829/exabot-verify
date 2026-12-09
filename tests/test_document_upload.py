"""Tests for SheerID's docUpload step: request shape, response handling, errors."""
import time
import unittest
from unittest import mock

from utils.sheerid_base import BaseSheerIDVerifier, SheerIDStepError

PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 64
VERIFICATION_ID = "6929436b50d7dc18638890d0"


class Recorder:
    """Replace ``_request`` and record every call the verifier makes."""

    def __init__(self):
        self.calls = []
        self.script = {}

    def __call__(self, method, url, body=None, timeout=None):
        self.calls.append({"method": method, "url": url, "body": body})
        for suffix, response in self.script.items():
            if url.endswith(suffix):
                return response
        return {"currentStep": "docUpload"}, 200

    def urls(self):
        return [call["url"] for call in self.calls]


def make_verifier(recorder):
    verifier = BaseSheerIDVerifier(verification_id=VERIFICATION_ID)
    verifier._request = recorder
    verifier._upload_to_s3 = lambda url, content, mime: True
    return verifier


class DocumentDescriptorTests(unittest.TestCase):
    def setUp(self):
        self.verifier = BaseSheerIDVerifier(verification_id=VERIFICATION_ID)

    def test_valid_png_descriptor_uses_the_real_byte_length(self):
        descriptor = self.verifier._document_descriptor(
            "student_card.png", "image/png", PNG
        )
        self.assertEqual(descriptor["fileName"], "student_card.png")
        self.assertEqual(descriptor["mimeType"], "image/png")
        self.assertEqual(descriptor["fileSize"], len(PNG))

    def test_declared_mime_must_match_the_bytes(self):
        with self.assertRaisesRegex(ValueError, "image/jpeg"):
            self.verifier._document_descriptor("card.png", "image/png", b"\xff\xd8\xff\xe0")

    def test_empty_file_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "outside SheerID"):
            self.verifier._document_descriptor("card.png", "image/png", b"")

    def test_file_larger_than_ten_megabytes_is_rejected(self):
        oversized = b"\x89PNG\r\n\x1a\n" + b"0" * (self.verifier.MAX_UPLOAD_BYTES)
        with self.assertRaisesRegex(ValueError, "outside SheerID"):
            self.verifier._document_descriptor("card.png", "image/png", oversized)

    def test_unsupported_mime_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "Unsupported document MIME"):
            self.verifier._document_descriptor("card.gif", "image/gif", b"GIF89a")

    def test_file_name_must_not_contain_a_path(self):
        with self.assertRaisesRegex(ValueError, "must not contain a path"):
            self.verifier._document_descriptor("../card.png", "image/png", PNG)


class InitiateUploadTests(unittest.TestCase):
    def _documents(self, **overrides):
        document = {
            "documentId": "doc-1",
            "status": "PENDING",
            "mimeType": "image/png",
            "fileSize": len(PNG),
            "uploadUrl": "https://upload.example.com/1",
        }
        document.update(overrides)
        return [document]

    def test_http_400_is_reported_with_status_and_error_ids(self):
        recorder = Recorder()
        script = {
            "/step/docUpload": (
                {
                    "currentStep": "error",
                    "errorIds": ["invalidRequest"],
                    "systemErrorMessage": "Not the current step",
                },
                400,
            )
        }
        recorder.script = script
        verifier = make_verifier(recorder)
        descriptor = verifier._document_descriptor("card.png", "image/png", PNG)

        with self.assertRaises(SheerIDStepError) as caught:
            verifier._initiate_document_upload([descriptor])

        error = caught.exception
        self.assertEqual(error.http_status, 400)
        self.assertEqual(error.error_ids, ["invalidRequest"])
        self.assertIn("HTTP 400", str(error))
        self.assertIn("invalidRequest", str(error))
        self.assertIn("Not the current step", str(error))

    def test_the_body_matches_the_documented_schema(self):
        recorder = Recorder()
        recorder.script = {
            "/step/docUpload": ({"currentStep": "docUpload", "documents": self._documents()}, 200)
        }
        verifier = make_verifier(recorder)
        descriptor = verifier._document_descriptor("card.png", "image/png", PNG)

        verifier._initiate_document_upload([descriptor])

        body = recorder.calls[0]["body"]
        self.assertEqual(list(body), ["files"])
        self.assertEqual(body["files"], [descriptor])
        self.assertEqual(recorder.calls[0]["method"], "POST")

    def test_missing_documents_list_is_explained(self):
        recorder = Recorder()
        recorder.script = {"/step/docUpload": ({"currentStep": "docUpload"}, 200)}
        verifier = make_verifier(recorder)
        descriptor = verifier._document_descriptor("card.png", "image/png", PNG)

        with self.assertRaisesRegex(SheerIDStepError, "no documents list"):
            verifier._initiate_document_upload([descriptor])

    def test_empty_documents_list_is_explained(self):
        recorder = Recorder()
        recorder.script = {"/step/docUpload": ({"documents": []}, 200)}
        verifier = make_verifier(recorder)
        descriptor = verifier._document_descriptor("card.png", "image/png", PNG)

        with self.assertRaisesRegex(SheerIDStepError, "response contains no documents"):
            verifier._initiate_document_upload([descriptor])

    def test_document_level_errors_are_surfaced(self):
        recorder = Recorder()
        recorder.script = {
            "/step/docUpload": (
                {"documents": self._documents(errors=[{"code": "FILE_TOO_LARGE"}])},
                200,
            )
        }
        verifier = make_verifier(recorder)
        descriptor = verifier._document_descriptor("card.png", "image/png", PNG)

        with self.assertRaisesRegex(SheerIDStepError, "FILE_TOO_LARGE"):
            verifier._initiate_document_upload([descriptor])

    def test_document_without_upload_url_is_rejected(self):
        recorder = Recorder()
        documents = self._documents(status="FINISHED")
        documents[0].pop("uploadUrl")
        recorder.script = {"/step/docUpload": ({"documents": documents}, 200)}
        verifier = make_verifier(recorder)
        descriptor = verifier._document_descriptor("card.png", "image/png", PNG)

        with self.assertRaisesRegex(SheerIDStepError, "no usable uploadUrl"):
            verifier._initiate_document_upload([descriptor])

    def test_registered_mime_mismatch_is_rejected(self):
        recorder = Recorder()
        recorder.script = {
            "/step/docUpload": ({"documents": self._documents(mimeType="image/jpeg")}, 200)
        }
        verifier = make_verifier(recorder)
        descriptor = verifier._document_descriptor("card.png", "image/png", PNG)

        with self.assertRaisesRegex(SheerIDStepError, "image/jpeg"):
            verifier._initiate_document_upload([descriptor])

    def test_returned_submission_url_is_used(self):
        recorder = Recorder()
        recorder.script = {
            "/step/docUpload": (
                {
                    "documents": self._documents(),
                    "submissionUrl": f"/rest/v2/verification/{VERIFICATION_ID}/step/completeDocUpload",
                },
                200,
            )
        }
        verifier = make_verifier(recorder)
        descriptor = verifier._document_descriptor("card.png", "image/png", PNG)

        _, submission_url = verifier._initiate_document_upload([descriptor])

        self.assertEqual(
            submission_url,
            f"https://services.sheerid.com/rest/v2/verification/{VERIFICATION_ID}/step/completeDocUpload",
        )

    def test_submission_url_outside_sheerid_is_ignored(self):
        recorder = Recorder()
        recorder.script = {
            "/step/docUpload": (
                {
                    "documents": self._documents(),
                    "submissionUrl": "https://attacker.example.com/complete",
                },
                200,
            )
        }
        verifier = make_verifier(recorder)
        descriptor = verifier._document_descriptor("card.png", "image/png", PNG)

        _, submission_url = verifier._initiate_document_upload([descriptor])

        self.assertTrue(submission_url.startswith("https://services.sheerid.com/"))


class UploadAndCompleteTests(unittest.TestCase):
    def test_upload_failure_reports_the_storage_status(self):
        recorder = Recorder()
        recorder.script = {
            "/step/docUpload": (
                {
                    "documents": [
                        {
                            "status": "PENDING",
                            "mimeType": "image/png",
                            "uploadUrl": "https://upload.example.com/1",
                        }
                    ]
                },
                200,
            )
        }
        verifier = make_verifier(recorder)
        descriptor = verifier._document_descriptor("card.png", "image/png", PNG)
        documents, _ = verifier._initiate_document_upload([descriptor])

        def failing_upload(url, content, mime):
            verifier._last_upload_status = 403
            return False

        verifier._upload_to_s3 = failing_upload

        with self.assertRaisesRegex(SheerIDStepError, "HTTP 403"):
            verifier._upload_documents(documents, [PNG])

    def test_complete_upload_requires_pending_or_success(self):
        recorder = Recorder()
        recorder.script = {"/step/completeDocUpload": ({"currentStep": "docUpload"}, 200)}
        verifier = make_verifier(recorder)

        with self.assertRaisesRegex(SheerIDStepError, "did not confirm"):
            verifier._complete_document_upload()

    def test_email_loop_is_cancelled_before_upload(self):
        recorder = Recorder()

        def scripted(method, url, body=None, timeout=None):
            recorder.calls.append({"method": method, "url": url, "body": body})
            if method == "GET":
                return {"currentStep": "emailLoop"}, 200
            if method == "DELETE":
                return {"currentStep": "docUpload"}, 200
            return {"currentStep": "docUpload"}, 200

        verifier = make_verifier(scripted)

        step = verifier._advance_to_document_upload("emailLoop")

        self.assertEqual(step, "docUpload")
        # The step is read from SheerID, then the loop is cancelled with DELETE.
        self.assertEqual([call["method"] for call in recorder.calls], ["GET", "DELETE"])
        self.assertTrue(recorder.calls[1]["url"].endswith("/step/emailLoop"))

    def test_email_loop_never_uses_the_api_token_endpoints(self):
        """resume and retrieveToken need a SheerID API token; the bot has none."""
        recorder = Recorder()

        def scripted(method, url, body=None, timeout=None):
            recorder.calls.append({"method": method, "url": url, "body": body})
            if method == "GET":
                return {"currentStep": "emailLoop"}, 200
            return {"currentStep": "docUpload"}, 200

        verifier = make_verifier(scripted)

        verifier._advance_to_document_upload("emailLoop")

        urls = recorder.urls()
        self.assertFalse(any(url.endswith("/resume") for url in urls))
        self.assertFalse(any("retrieveToken" in url for url in urls))
        self.assertFalse(any(call["method"] == "POST" for call in recorder.calls))

    def test_email_loop_already_finished_is_not_an_error(self):
        """invalidStep can mean SheerID already moved on; use the real step."""
        steps = iter(["emailLoop", "docUpload"])

        def scripted(method, url, body=None, timeout=None):
            if method == "GET":
                return {"currentStep": next(steps, "docUpload")}, 200
            return {"currentStep": "error", "errorIds": ["invalidStep"]}, 400

        verifier = make_verifier(scripted)

        step = verifier._advance_to_document_upload("emailLoop")

        self.assertEqual(step, "docUpload")

    def test_other_waiting_steps_are_not_uploaded(self):
        def scripted(method, url, body=None, timeout=None):
            return {"currentStep": "smsLoop"}, 200

        verifier = make_verifier(scripted)

        with self.assertRaisesRegex(SheerIDStepError, "not 'docUpload'"):
            verifier._advance_to_document_upload("smsLoop")

    def test_email_loop_failure_keeps_the_http_status(self):
        def scripted(method, url, body=None, timeout=None):
            if method == "GET":
                return {"currentStep": "emailLoop"}, 200
            return {"currentStep": "error", "errorIds": ["invalidStep"]}, 400

        verifier = make_verifier(scripted)

        with self.assertRaises(SheerIDStepError) as caught:
            verifier._advance_to_document_upload("emailLoop")

        self.assertEqual(caught.exception.http_status, 400)
        self.assertIn("Email loop skip", str(caught.exception))
        self.assertIn("email code", str(caught.exception))

    def test_failure_result_exposes_the_step_error(self):
        verifier = make_verifier(Recorder())
        error = SheerIDStepError(
            "Document upload: SheerID rejected the request (HTTP 400)",
            step="Document upload",
            http_status=400,
            error_ids=["invalidRequest"],
            current_step="emailLoop",
        )

        result = verifier._verification_failure(error)

        self.assertFalse(result["success"])
        self.assertEqual(result["step_error"]["http_status"], 400)
        self.assertEqual(result["step_error"]["error_ids"], ["invalidRequest"])
        self.assertEqual(result["step_error"]["current_step"], "emailLoop")
        self.assertIn("HTTP 400", result["message"])


class SpotifyDocumentFlowTests(unittest.TestCase):
    """The whole flow with SheerID mocked: emailLoop -> upload -> complete."""

    def test_flow_skips_email_loop_and_uploads_the_document(self):
        import spotify.sheerid_verifier as spotify_module

        original = spotify_module.generate_image
        spotify_module.generate_image = lambda *a, **kw: PNG
        calls = []

        state = {"step": "collectStudentPersonalInfo"}

        def fake_request(method, url, body=None, timeout=None):
            calls.append((method, url, body))
            if method == "GET":
                return {"currentStep": state["step"]}, 200
            if url.endswith("/step/collectStudentPersonalInfo"):
                state["step"] = "emailLoop"
                return {"currentStep": "emailLoop"}, 200
            if url.endswith("/step/emailLoop"):
                state["step"] = "docUpload"
                return {"currentStep": "docUpload"}, 200
            if url.endswith("/step/docUpload"):
                return {
                    "documents": [
                        {
                            "status": "PENDING",
                            "mimeType": "image/png",
                            "fileSize": len(PNG),
                            "uploadUrl": "https://upload.example.com/1",
                        }
                    ],
                    "submissionUrl": f"/rest/v2/verification/{VERIFICATION_ID}/step/completeDocUpload",
                }, 200
            return {"currentStep": "pending"}, 200

        verifier = spotify_module.SheerIDVerifier(VERIFICATION_ID)
        uploads = []

        def fake_upload(url, content, mime):
            uploads.append((url, len(content), mime))
            return True

        try:
            verifier.captcha_solver = None
            verifier.captcha_token = "manual-token"
            verifier._manual_captcha_token = True
            verifier._request = fake_request
            verifier._upload_to_s3 = fake_upload
            # No real temporary mailbox: the test must not wait for an email.
            with mock.patch(
                "utils.sheerid_base.temp_email.create_inbox", return_value=None
            ):
                result = verifier.verify()
        finally:
            verifier.close()
            spotify_module.generate_image = original

        self.assertTrue(result["success"], result.get("message"))
        self.assertEqual(uploads, [("https://upload.example.com/1", len(PNG), "image/png")])
        paths = [
            url.rsplit("/rest/v2/verification/", 1)[-1]
            for method, url, _ in calls
            if method != "GET"
        ]
        self.assertEqual(
            paths,
            [
                f"{VERIFICATION_ID}/step/collectStudentPersonalInfo",
                f"{VERIFICATION_ID}/step/emailLoop",
                f"{VERIFICATION_ID}/step/docUpload",
                f"{VERIFICATION_ID}/step/completeDocUpload",
            ],
        )


class VerificationSessionTests(unittest.TestCase):
    """A link SheerID closed must stop with a clear reason, not a 401."""

    PROGRAM_ID = "6801234567890abcdef1234"

    def _verifier(self, scripted):
        verifier = BaseSheerIDVerifier(
            verification_id=VERIFICATION_ID, program_id=self.PROGRAM_ID
        )
        verifier._request = scripted
        return verifier

    def test_errored_verification_stops_with_a_clear_reason(self):
        calls = []

        def scripted(method, url, body=None, timeout=None):
            calls.append((method, url, body))
            if method == "GET":
                return (
                    {
                        "verificationId": VERIFICATION_ID,
                        "currentStep": "error",
                        "errorIds": ["invalidStep"],
                        "systemErrorMessage": "can not perform step",
                    },
                    200,
                )
            raise AssertionError(f"no step should be posted: {method} {url}")

        verifier = self._verifier(scripted)

        with self.assertRaises(SheerIDStepError) as caught:
            verifier.submit_collect_step(
                "collectStudentPersonalInfo", {"firstName": "A", "lastName": "B"}
            )

        self.assertIn("Open the offer page again", str(caught.exception))
        self.assertEqual(caught.exception.error_ids, ["invalidStep"])
        self.assertEqual([method for method, _, _ in calls], ["GET"])

    def test_old_verification_on_the_same_step_is_still_submitted(self):
        created_ms = int((time.time() - 3 * 3600) * 1000)
        urls = []

        def scripted(method, url, body=None, timeout=None):
            urls.append(url)
            if method == "GET":
                return {"currentStep": "collectStudentPersonalInfo", "created": created_ms}, 200
            return {"currentStep": "docUpload"}, 200

        verifier = self._verifier(scripted)
        verifier.submit_collect_step("collectStudentPersonalInfo", {"firstName": "A"})

        self.assertEqual(verifier.verification_id, VERIFICATION_ID)
        self.assertIn(f"/{VERIFICATION_ID}/step/collectStudentPersonalInfo", urls[-1])

    def test_recent_verification_on_the_same_step_is_submitted_directly(self):
        urls = []

        def scripted(method, url, body=None, timeout=None):
            urls.append(url)
            if method == "GET":
                return {
                    "currentStep": "collectStudentPersonalInfo",
                    "created": int(time.time() * 1000),
                }, 200
            return {"currentStep": "docUpload"}, 200

        verifier = self._verifier(scripted)
        verifier.submit_collect_step("collectStudentPersonalInfo", {"firstName": "A"})

        self.assertEqual(verifier.verification_id, VERIFICATION_ID)
        self.assertIsNone(verifier.previous_verification_id)
        self.assertIn(f"/{VERIFICATION_ID}/step/collectStudentPersonalInfo", urls[-1])

    def test_unknown_verification_stops_with_a_clear_reason(self):
        def scripted(method, url, body=None, timeout=None):
            if method == "GET":
                return {"currentStep": "error", "errorIds": ["verificationNotFound"]}, 404
            raise AssertionError(f"no step should be posted: {method} {url}")

        verifier = self._verifier(scripted)

        with self.assertRaises(SheerIDStepError) as caught:
            verifier.submit_collect_step("collectStudentPersonalInfo", {"firstName": "A"})

        self.assertIn("Open the offer page again", str(caught.exception))
        self.assertEqual(caught.exception.http_status, 404)

    def test_unexpected_step_is_refused_instead_of_posted(self):
        def scripted(method, url, body=None, timeout=None):
            if method == "GET":
                return {"currentStep": "smsLoop", "created": int(time.time() * 1000)}, 200
            raise AssertionError("no step should be submitted")

        verifier = self._verifier(scripted)

        with self.assertRaisesRegex(SheerIDStepError, "expects 'smsLoop'"):
            verifier.submit_collect_step("collectStudentPersonalInfo", {"firstName": "A"})

    def test_collect_step_cancels_the_email_loop_at_once(self):
        calls = []

        def scripted(method, url, body=None, timeout=None):
            calls.append((method, url))
            if method == "GET":
                return {
                    "currentStep": "collectStudentPersonalInfo",
                    "created": int(time.time() * 1000),
                }, 200
            if method == "DELETE":
                return {"currentStep": "docUpload"}, 200
            return {"currentStep": "emailLoop"}, 200

        verifier = self._verifier(scripted)
        payload, _ = verifier.submit_collect_step(
            "collectStudentPersonalInfo", {"firstName": "A"}
        )

        self.assertEqual(payload["currentStep"], "docUpload")
        self.assertEqual(calls[-1][0], "DELETE")
        self.assertTrue(calls[-1][1].endswith(f"/{VERIFICATION_ID}/step/emailLoop"))

    def test_already_past_the_info_step_is_not_submitted_again(self):
        def scripted(method, url, body=None, timeout=None):
            if method == "GET":
                return {"currentStep": "docUpload", "created": int(time.time() * 1000)}, 200
            raise AssertionError("no step should be submitted")

        verifier = self._verifier(scripted)
        payload, _ = verifier.submit_collect_step(
            "collectStudentPersonalInfo", {"firstName": "A"}
        )

        self.assertEqual(payload["currentStep"], "docUpload")


if __name__ == "__main__":
    unittest.main()
