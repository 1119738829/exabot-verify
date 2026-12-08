"""End-to-end HTTP tests for the CAPTCHA solver (real sockets, fake service).

These tests start a local HTTP server that implements the CapSolver
``createTask`` / ``getTaskResult`` contract over real TCP sockets, and run the
*unmodified* production code path against it (``CaptchaSolver._solve_capsolver``
-> ``_post_json`` -> ``_poll_task_result``).

What they do prove: the request payloads, the endpoint paths, JSON decoding,
status handling, error handling, transient retries and timeout behaviour.

What they do not prove: that api.capsolver.com accepts the request. That needs a
real API key and outbound network access (see ``tests/README`` note in the main
README: "Testing CAPTCHA integration").
"""
import json
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import spotify.sheerid_verifier as spotify_module
from utils.captcha_solver import CaptchaSolver


class CapSolverStubHandler(BaseHTTPRequestHandler):
    """Tiny CapSolver-compatible HTTP endpoint backed by a scripted queue."""

    protocol_version = "HTTP/1.1"

    def log_message(self, *args):  # keep the test output clean
        pass

    def do_POST(self):
        length = int(self.headers.get("Content-Length", 0) or 0)
        raw = self.rfile.read(length) or b"{}"
        try:
            payload = json.loads(raw)
        except ValueError:
            payload = {}

        self.server.calls.append((self.path, payload))  # type: ignore[attr-defined]
        queue = self.server.script.get(self.path, [])  # type: ignore[attr-defined]
        if queue:
            status, body = queue[0]
            if callable(body):
                # A callable entry is not consumed: it answers every request
                status, body = body(payload)
            else:
                queue.pop(0)
        else:
            status, body = 200, {"errorId": 1, "errorCode": "UNEXPECTED_REQUEST"}

        raw_body = body if isinstance(body, bytes) else json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw_body)))
        self.end_headers()
        self.wfile.write(raw_body)


class LocalCapSolverServerMixin:
    """Starts the local CapSolver-compatible server for a test case."""

    @classmethod
    def setUpClass(cls):
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), CapSolverStubHandler)
        cls.server.daemon_threads = True
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.base_url = f"http://127.0.0.1:{cls.server.server_port}"

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join(timeout=5)

    def setUp(self):
        self.server.calls = []
        self.server.script = {}

    def make_solver(self, **kwargs):
        solver = CaptchaSolver(
            service="capsolver",
            api_key=kwargs.pop("api_key", "capsolver-test-key"),
            timeout=kwargs.pop("timeout", 10),
            sitekey=kwargs.pop("sitekey", "sheerid-sitekey"),
            page_url="https://services.sheerid.com/verify/",
            poll_interval=1,
            api_base=self.base_url,
            **kwargs,
        )
        # Do not wait between polls - the HTTP round trip is real, the sleep is not
        solver._sleep = lambda: None
        self.addCleanup(solver.close)
        return solver


class CapSolverIntegrationTests(LocalCapSolverServerMixin, unittest.TestCase):
    """createTask / getTaskResult behaviour over real sockets."""

    # ------------------------------------------------------------------
    # Happy paths
    # ------------------------------------------------------------------
    def test_creates_and_polls_until_ready(self):
        self.server.script = {
            "/createTask": [(200, {"errorId": 0, "taskId": "task-abc"})],
            "/getTaskResult": [
                (200, {"errorId": 0, "status": "idle"}),
                (200, {"errorId": 0, "status": "processing"}),
                (
                    200,
                    {
                        "errorId": 0,
                        "status": "ready",
                        "solution": {"gRecaptchaResponse": "solved-token"},
                    },
                ),
            ],
        }

        solver = self.make_solver()
        self.assertEqual(solver.solve_hcaptcha(), "solved-token")

        paths = [path for path, _ in self.server.calls]
        self.assertEqual(
            paths, ["/createTask", "/getTaskResult", "/getTaskResult", "/getTaskResult"]
        )

        create_payload = self.server.calls[0][1]
        self.assertEqual(create_payload["clientKey"], "capsolver-test-key")
        self.assertEqual(
            create_payload["task"],
            {
                "type": "HCaptchaTaskProxyLess",
                "websiteURL": "https://services.sheerid.com/verify/",
                "websiteKey": "sheerid-sitekey",
            },
        )

        poll_payload = self.server.calls[1][1]
        self.assertEqual(poll_payload, {"clientKey": "capsolver-test-key", "taskId": "task-abc"})

    def test_turnstile_uses_turnstile_task_and_token_key(self):
        self.server.script = {
            "/createTask": [(200, {"errorId": 0, "taskId": "ts-1"})],
            "/getTaskResult": [
                (200, {"errorId": 0, "status": "ready", "solution": {"token": "ts-token"}})
            ],
        }
        solver = self.make_solver(sitekey="0x4AAAAAAAturnstilekey")
        self.assertEqual(solver.solve_hcaptcha(), "ts-token")
        self.assertEqual(
            self.server.calls[0][1]["task"]["type"], "AntiTurnstileTaskProxyLess"
        )

    def test_recaptcha_v3_task_contains_page_action(self):
        self.server.script = {
            "/createTask": [(200, {"errorId": 0, "taskId": "rc-1"})],
            "/getTaskResult": [
                (
                    200,
                    {
                        "errorId": 0,
                        "status": "ready",
                        "solution": {"gRecaptchaResponse": "rc-token"},
                    },
                )
            ],
        }
        solver = self.make_solver(sitekey="6LcExampleSiteKey", page_action="submit")
        self.assertEqual(solver.solve_hcaptcha(), "rc-token")
        task = self.server.calls[0][1]["task"]
        self.assertEqual(task["type"], "ReCaptchaV3TaskProxyLess")
        self.assertEqual(task["pageAction"], "submit")

    # ------------------------------------------------------------------
    # Failure handling
    # ------------------------------------------------------------------
    def test_create_task_error_does_not_poll(self):
        self.server.script = {
            "/createTask": [
                (
                    200,
                    {
                        "errorId": 1,
                        "errorCode": "ERROR_ZERO_BALANCE",
                        "errorDescription": "no balance",
                    },
                )
            ]
        }
        solver = self.make_solver()
        self.assertIsNone(solver.solve_hcaptcha())
        self.assertEqual([path for path, _ in self.server.calls], ["/createTask"])

    def test_task_error_while_polling(self):
        self.server.script = {
            "/createTask": [(200, {"errorId": 0, "taskId": "t-err"})],
            "/getTaskResult": [
                (200, {"errorId": 1, "errorCode": "ERROR_CAPTCHA_UNSOLVABLE"})
            ],
        }
        solver = self.make_solver()
        self.assertIsNone(solver.solve_hcaptcha())

    def test_unexpected_status(self):
        self.server.script = {
            "/createTask": [(200, {"errorId": 0, "taskId": "t-weird"})],
            "/getTaskResult": [(200, {"errorId": 0, "status": "exploded"})],
        }
        solver = self.make_solver()
        self.assertIsNone(solver.solve_hcaptcha())

    def test_ready_without_token_is_a_failure(self):
        self.server.script = {
            "/createTask": [(200, {"errorId": 0, "taskId": "t-empty"})],
            "/getTaskResult": [(200, {"errorId": 0, "status": "ready", "solution": {}})],
        }
        solver = self.make_solver()
        self.assertIsNone(solver.solve_hcaptcha())

    def test_non_json_response(self):
        self.server.script = {"/createTask": [(500, b"<html>gateway error</html>")]}
        solver = self.make_solver()
        self.assertIsNone(solver.solve_hcaptcha())

    def test_missing_task_id(self):
        self.server.script = {"/createTask": [(200, {"errorId": 0})]}
        solver = self.make_solver()
        self.assertIsNone(solver.solve_hcaptcha())

    def test_transient_server_errors_are_retried(self):
        self.server.script = {
            "/createTask": [(200, {"errorId": 0, "taskId": "t-flaky"})],
            "/getTaskResult": [
                (503, {"errorId": 0}),
                (429, {"errorId": 0}),
                (
                    200,
                    {
                        "errorId": 0,
                        "status": "ready",
                        "solution": {"gRecaptchaResponse": "recovered"},
                    },
                ),
            ],
        }
        solver = self.make_solver(max_transient_errors=3)
        self.assertEqual(solver.solve_hcaptcha(), "recovered")
        self.assertEqual(len(self.server.calls), 4)

    def test_gives_up_after_too_many_transient_errors(self):
        self.server.script = {
            "/createTask": [(200, {"errorId": 0, "taskId": "t-down"})],
            "/getTaskResult": [(502, {"errorId": 0})] * 10,
        }
        solver = self.make_solver(max_transient_errors=2)
        self.assertIsNone(solver.solve_hcaptcha())
        # createTask + 1 real try + 2 retries
        self.assertEqual(len(self.server.calls), 4)

    def test_timeout_when_never_ready(self):
        self.server.script = {
            "/createTask": [(200, {"errorId": 0, "taskId": "t-slow"})],
            "/getTaskResult": [
                (200, lambda payload: (200, {"errorId": 0, "status": "processing"}))
            ],
        }
        # 0.3s deadline: the server keeps answering "processing" until we give up
        solver = self.make_solver(timeout=0.3)
        self.assertIsNone(solver.solve_hcaptcha())
        self.assertGreater(len(self.server.calls), 2)

    def test_unreachable_endpoint_is_handled(self):
        solver = CaptchaSolver(
            service="capsolver",
            api_key="k",
            timeout=5,
            sitekey="s",
            poll_interval=1,
            # Port 1 is not listening: the connection is refused
            api_base="http://127.0.0.1:1",
        )
        solver._sleep = lambda: None
        self.addCleanup(solver.close)
        self.assertIsNone(solver.solve_hcaptcha())

    # ------------------------------------------------------------------
    # Security
    # ------------------------------------------------------------------
    def test_api_key_is_never_logged(self):
        self.server.script = {
            "/createTask": [
                (
                    200,
                    {
                        "errorId": 1,
                        "errorCode": "ERROR_KEY_DENIED_ACCESS",
                        "errorDescription": "denied",
                    },
                )
            ]
        }
        solver = self.make_solver(api_key="super-secret-key-value")
        with self.assertLogs("utils.captcha_solver", level="DEBUG") as captured:
            self.assertIsNone(solver.solve_hcaptcha())
        output = "\n".join(captured.output)
        self.assertNotIn("super-secret-key-value", output)
        self.assertIn("ERROR_KEY_DENIED_ACCESS", output)

    def test_api_base_defaults_to_capsolver(self):
        solver = CaptchaSolver()
        self.addCleanup(solver.close)
        self.assertEqual(solver.capsolver_api_base, "https://api.capsolver.com")


class VerifierSolverIntegrationTests(LocalCapSolverServerMixin, unittest.TestCase):
    """The real solver feeds the real verifier flow (SheerID itself is stubbed)."""

    def test_verifier_uses_a_token_solved_over_http(self):
        self.server.script = {
            "/createTask": [(200, {"errorId": 0, "taskId": "flow-task"})],
            "/getTaskResult": [
                (200, {"errorId": 0, "status": "processing"}),
                (
                    200,
                    {
                        "errorId": 0,
                        "status": "ready",
                        "solution": {"gRecaptchaResponse": "wire-token"},
                    },
                ),
            ],
        }
        solver = self.make_solver()

        original_generate_image = spotify_module.generate_image
        spotify_module.generate_image = lambda *a, **kw: b"\x89PNG fake"
        verifier = spotify_module.SheerIDVerifier("6929436b50d7dc18638890d0")
        sheerid_requests = []

        state = {"step": "collectStudentPersonalInfo"}

        def fake_request(method, url, body=None, timeout=None):
            sheerid_requests.append({"url": url, "body": body})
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
            return {"currentStep": "pending"}, 200

        try:
            verifier.captcha_solver = solver
            verifier._request = fake_request
            verifier._upload_to_s3 = lambda url, content, mime: True

            result = verifier.verify()
        finally:
            verifier.close()
            spotify_module.generate_image = original_generate_image

        self.assertTrue(result["success"])
        # The token that travelled through createTask/getTaskResult is the one
        # SheerID received as a top-level field of the step 2 body.
        step2_request = next(
            request
            for request in sheerid_requests
            if request["url"].endswith("/step/collectStudentPersonalInfo")
        )
        token_sent_to_sheerid = step2_request["body"]["captchaToken"]
        self.assertNotIn("captchaToken", step2_request["body"]["metadata"])
        self.assertEqual(token_sent_to_sheerid, "wire-token")
        self.assertEqual(
            [path for path, _ in self.server.calls],
            ["/createTask", "/getTaskResult", "/getTaskResult"],
        )


if __name__ == "__main__":
    unittest.main()
