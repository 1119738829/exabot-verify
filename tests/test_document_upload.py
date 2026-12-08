"""Tests for SheerID's docUpload step: request shape, response handling, errors."""
import unittest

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
            if url.endswith("/step/emailLoop"):
                return {"currentStep": "docUpload"}, 200
            return {"currentStep": "docUpload"}, 200

        verifier = make_verifier(scripted)

        step = verifier._advance_to_document_upload("emailLoop")

        self.assertEqual(step, "docUpload")
        self.assertEqual(recorder.calls[0]["method"], "DELETE")
        self.assertTrue(recorder.calls[0]["url"].endswith("/step/emailLoop"))

    def test_other_waiting_steps_are_not_uploaded(self):
        verifier = make_verifier(Recorder())

        with self.assertRaisesRegex(SheerIDStepError, "not 'docUpload'"):
            verifier._advance_to_document_upload("smsLoop")

    def test_email_loop_failure_keeps_the_http_status(self):
        def scripted(method, url, body=None, timeout=None):
            return {"currentStep": "error", "errorIds": ["invalidRequest"]}, 400

        verifier = make_verifier(scripted)

        with self.assertRaises(SheerIDStepError) as caught:
            verifier._advance_to_document_upload("emailLoop")

        self.assertEqual(caught.exception.http_status, 400)
        self.assertIn("Email loop skip", str(caught.exception))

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

        def fake_request(method, url, body=None, timeout=None):
            calls.append((method, url, body))
            if url.endswith("/step/collectStudentPersonalInfo"):
                return {"currentStep": "emailLoop"}, 200
            if url.endswith("/step/emailLoop"):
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
            result = verifier.verify()
        finally:
            verifier.close()
            spotify_module.generate_image = original

        self.assertTrue(result["success"], result.get("message"))
        self.assertEqual(uploads, [("https://upload.example.com/1", len(PNG), "image/png")])
        paths = [url.rsplit("/rest/v2/verification/", 1)[-1] for _, url, _ in calls]
        self.assertEqual(
            paths,
            [
                f"{VERIFICATION_ID}/step/collectStudentPersonalInfo",
                f"{VERIFICATION_ID}/step/emailLoop",
                f"{VERIFICATION_ID}/step/docUpload",
                f"{VERIFICATION_ID}/step/completeDocUpload",
            ],
        )


if __name__ == "__main__":
    unittest.main()
