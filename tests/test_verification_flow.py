"""End-to-end flow test for a platform verifier with the SheerID API mocked."""
import unittest

import spotify.sheerid_verifier as spotify_module
from utils import platforms


class FakeSolver:
    def __init__(self, token="solved-token"):
        self.token = token
        self.calls = 0

    def is_enabled(self):
        return True

    def solve_hcaptcha(self, sitekey=None, page_url=None):
        self.calls += 1
        return self.token


class VerificationFlowTests(unittest.TestCase):
    def setUp(self):
        self._original_generate_image = spotify_module.generate_image
        spotify_module.generate_image = lambda *args, **kwargs: b"\x89PNG fake"

    def tearDown(self):
        spotify_module.generate_image = self._original_generate_image

    def _run_flow(self, captcha_token=None):
        verifier = spotify_module.SheerIDVerifier("6929436b50d7dc18638890d0")
        solver = FakeSolver()
        verifier.captcha_solver = solver
        requests = []

        state = {"step": "collectStudentPersonalInfo"}

        def fake_request(method, url, body=None, timeout=None):
            requests.append({"method": method, "url": url, "body": body})
            if method == "GET":
                return {"currentStep": state["step"]}, 200
            if url.endswith("/step/collectStudentPersonalInfo"):
                state["step"] = "docUpload"
                return {"currentStep": "docUpload"}, 200
            if url.endswith("/step/docUpload"):
                return {
                    "currentStep": "docUpload",
                    "documents": [
                        {
                            "documentId": "doc-1",
                            "status": "PENDING",
                            "mimeType": "image/png",
                            "fileSize": len(b"\x89PNG fake"),
                            "uploadUrl": "https://s3.example/upload",
                        }
                    ],
                    "submissionUrl": (
                        "/rest/v2/verification/6929436b50d7dc18638890d0/step/completeDocUpload"
                    ),
                }, 200
            if url.endswith("/step/completeDocUpload"):
                return {"currentStep": "pending"}, 200
            return {"currentStep": "docUpload"}, 200

        verifier._request = fake_request
        verifier._upload_to_s3 = lambda url, content, mime: True

        result = verifier.verify(captcha_token=captcha_token)
        return result, requests, solver

    def test_flow_succeeds_and_records_the_program_id(self):
        result, requests, solver = self._run_flow()

        self.assertTrue(result["success"])
        self.assertTrue(result["pending"])
        # no manual token -> the configured solver is used automatically
        self.assertEqual(solver.calls, 1)
        # The step is confirmed with a status read before anything is submitted.
        self.assertEqual(requests[0]["method"], "GET")

        # The token is a top-level body field and must not be nested in metadata.
        step2 = next(
            request
            for request in requests
            if request["url"].endswith("/step/collectStudentPersonalInfo")
        )
        self.assertEqual(step2["body"]["captchaToken"], "solved-token")
        self.assertNotIn("captchaToken", step2["body"]["metadata"])
        referer = step2["body"]["metadata"]["refererUrl"]
        self.assertIn(platforms.get_program_id("spotify"), referer)

    def test_manual_captcha_token_is_injected(self):
        result, requests, solver = self._run_flow(captcha_token="manual-token")
        self.assertTrue(result["success"])
        step2 = next(
            request
            for request in requests
            if request["url"].endswith("/step/collectStudentPersonalInfo")
        )
        self.assertEqual(step2["body"]["captchaToken"], "manual-token")
        self.assertNotIn("captchaToken", step2["body"]["metadata"])
        self.assertEqual(solver.calls, 0)

    def test_captcha_is_solved_automatically_when_missing(self):
        result, requests, solver = self._run_flow()
        self.assertTrue(result["success"])
        step2 = next(
            request
            for request in requests
            if request["url"].endswith("/step/collectStudentPersonalInfo")
        )
        self.assertEqual(step2["body"]["captchaToken"], "solved-token")
        self.assertNotIn("captchaToken", step2["body"]["metadata"])
        self.assertEqual(solver.calls, 1)

    def test_environment_override_is_used_in_the_referer_url(self):
        import os

        env_name = "SHEERID_PROGRAM_ID_SPOTIFY"
        previous = os.environ.get(env_name)
        os.environ[env_name] = "63fd266996552d469aea40e1"
        try:
            result, requests, solver = self._run_flow()
            step2 = next(
                request
                for request in requests
                if request["url"].endswith("/step/collectStudentPersonalInfo")
            )
            referer = step2["body"]["metadata"]["refererUrl"]
            self.assertIn("63fd266996552d469aea40e1", referer)
        finally:
            if previous is None:
                os.environ.pop(env_name, None)
            else:
                os.environ[env_name] = previous


if __name__ == "__main__":
    unittest.main()