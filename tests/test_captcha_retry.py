"""Tests for the automatic CAPTCHA retry logic in the shared SheerID base class."""
import unittest

from utils.sheerid_base import BaseSheerIDVerifier


class FakeResponse:
    def __init__(self, payload, status_code=200):
        self._payload = payload
        self.status_code = status_code

    def json(self):
        return self._payload


class FakeHTTPClient:
    def __init__(self, responses):
        self.responses = list(responses)
        self.requests = []
        self.closed = False

    def request(self, method, url, json=None, headers=None, timeout=None):
        self.requests.append({"method": method, "url": url, "body": json})
        if not self.responses:
            raise AssertionError("unexpected extra request")
        return self.responses.pop(0)

    def close(self):
        self.closed = True


class FakeSolver:
    def __init__(self, token="fresh-token"):
        self.token = token
        self.calls = 0

    def is_enabled(self):
        return True

    def solve_hcaptcha(self, sitekey=None, page_url=None):
        self.calls += 1
        return self.token


CAPTCHA_ERROR = {
    "currentStep": "error",
    "errorIds": ["invalidCaptchaToken"],
}


class CaptchaRetryTests(unittest.TestCase):
    def _verifier(self, responses, solver):
        verifier = BaseSheerIDVerifier(
            verification_id="abc123", captcha_solver=solver
        )
        verifier._http_client = FakeHTTPClient(responses)
        return verifier

    def test_rejected_token_is_retried_with_a_fresh_one(self):
        solver = FakeSolver()
        verifier = self._verifier(
            [FakeResponse(CAPTCHA_ERROR), FakeResponse({"currentStep": "docUpload"})],
            solver,
        )
        data, status = verifier._request(
            "POST", "https://services.sheerid.com/step", {"metadata": {}}
        )

        self.assertEqual(status, 200)
        self.assertEqual(data["currentStep"], "docUpload")
        self.assertEqual(solver.calls, 1)
        self.assertEqual(len(verifier.http_client.requests), 2)
        first_body = verifier.http_client.requests[0]["body"]
        second_body = verifier.http_client.requests[1]["body"]
        self.assertNotIn("captchaToken", first_body.get("metadata", {}))
        self.assertEqual(second_body["metadata"]["captchaToken"], "fresh-token")

    def test_retry_happens_at_most_once(self):
        solver = FakeSolver()
        verifier = self._verifier(
            [FakeResponse(CAPTCHA_ERROR), FakeResponse(CAPTCHA_ERROR)],
            solver,
        )
        data, _ = verifier._request(
            "POST", "https://services.sheerid.com/step", {"metadata": {}}
        )
        self.assertEqual(data["currentStep"], "error")
        self.assertEqual(solver.calls, 1)
        self.assertEqual(len(verifier.http_client.requests), 2)

    def test_no_retry_without_solver(self):
        verifier = self._verifier([FakeResponse(CAPTCHA_ERROR)], None)
        data, _ = verifier._request(
            "POST", "https://services.sheerid.com/step", {"metadata": {}}
        )
        self.assertEqual(data["currentStep"], "error")
        self.assertEqual(len(verifier.http_client.requests), 1)

    def test_no_retry_for_other_errors(self):
        solver = FakeSolver()
        verifier = self._verifier(
            [FakeResponse({"currentStep": "error", "errorIds": ["documentRejected"]})],
            solver,
        )
        verifier._request("POST", "https://services.sheerid.com/step", {"metadata": {}})
        self.assertEqual(solver.calls, 0)
        self.assertEqual(len(verifier.http_client.requests), 1)

    def test_original_body_is_not_mutated(self):
        solver = FakeSolver()
        verifier = self._verifier(
            [FakeResponse(CAPTCHA_ERROR), FakeResponse({"currentStep": "ok"})],
            solver,
        )
        body = {"metadata": {"refererUrl": "https://x"}}
        verifier._request("POST", "https://services.sheerid.com/step", body)
        self.assertNotIn("captchaToken", body["metadata"])

    def test_is_captcha_error_detection(self):
        self.assertTrue(BaseSheerIDVerifier._is_captcha_error(CAPTCHA_ERROR))
        self.assertTrue(
            BaseSheerIDVerifier._is_captcha_error(
                {"currentStep": "error", "errorIds": ["captchaRequired"]}
            )
        )
        self.assertFalse(
            BaseSheerIDVerifier._is_captcha_error({"currentStep": "pending"})
        )
        self.assertFalse(BaseSheerIDVerifier._is_captcha_error("not-a-dict"))


if __name__ == "__main__":
    unittest.main()