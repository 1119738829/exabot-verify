"""Tests for the CAPTCHA solving services (CapSolver, 2captcha, Anti-Captcha, CapMonster)."""
import os
import unittest

from utils import captcha_solver
from utils.captcha_solver import CaptchaSolver


class FakeResponse:
    def __init__(self, payload):
        self._payload = payload
        self.status_code = 200

    def json(self):
        return self._payload


class FakeHTTPClient:
    """Records requests and replays queued responses."""

    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []
        self.closed = False

    def post(self, url, data=None, json=None, params=None, timeout=None):
        self.calls.append({"url": url, "data": data, "json": json, "params": params})
        if not self.responses:
            raise AssertionError(f"unexpected request to {url}")
        return self.responses.pop(0)

    def get(self, url, params=None, timeout=None):
        self.calls.append({"url": url, "params": params})
        if not self.responses:
            raise AssertionError(f"unexpected request to {url}")
        return self.responses.pop(0)

    def close(self):
        self.closed = True


def make_solver(service="capsolver", responses=(), **kwargs):
    solver = CaptchaSolver(
        service=service,
        api_key=kwargs.pop("api_key", "test-key"),
        timeout=kwargs.pop("timeout", 10),
        sitekey=kwargs.pop("sitekey", "site-key"),
        page_url=kwargs.pop("page_url", "https://services.sheerid.com/verify/"),
        poll_interval=1,
        **kwargs,
    )
    solver._http_client = FakeHTTPClient(responses)
    solver._sleep = lambda: None  # do not sleep during tests
    return solver


class TaskTypeDetectionTests(unittest.TestCase):
    def test_detect_hcaptcha(self):
        self.assertEqual(CaptchaSolver.detect_task_type("a1b2c3"), "hcaptcha")

    def test_detect_turnstile(self):
        self.assertEqual(
            CaptchaSolver.detect_task_type("0x4AAAABBBBBBBBBBBBBBBBB"), "turnstile"
        )

    def test_detect_recaptcha(self):
        self.assertEqual(CaptchaSolver.detect_task_type("6Lc1234567890"), "recaptcha")

    def test_explicit_task_type_wins(self):
        solver = make_solver(task_type="turnstile")
        self.assertEqual(solver.resolve_task_type("site-key"), "turnstile")

    def test_service_aliases(self):
        solver = make_solver(service="capsolver.com")
        self.assertEqual(solver.service, "capsolver")
        solver = make_solver(service="2Captcha")
        self.assertEqual(solver.service, "2captcha")


class CapSolverTests(unittest.TestCase):
    def test_successful_solve(self):
        solver = make_solver(
            responses=[
                FakeResponse({"errorId": 0, "taskId": "task-1"}),
                FakeResponse(
                    {
                        "errorId": 0,
                        "status": "ready",
                        "solution": {"gRecaptchaResponse": "token-123"},
                    }
                ),
            ]
        )
        token = solver.solve_hcaptcha()
        self.assertEqual(token, "token-123")

        create_call = solver.http_client.calls[0]
        self.assertEqual(create_call["url"], "https://api.capsolver.com/createTask")
        self.assertEqual(create_call["json"]["clientKey"], "test-key")
        self.assertEqual(
            create_call["json"]["task"]["type"], "HCaptchaTaskProxyLess"
        )
        self.assertEqual(create_call["json"]["task"]["websiteKey"], "site-key")

        result_call = solver.http_client.calls[1]
        self.assertEqual(result_call["url"], "https://api.capsolver.com/getTaskResult")
        self.assertEqual(result_call["json"]["taskId"], "task-1")

    def test_turnstile_task_type(self):
        solver = make_solver(
            sitekey="0x4AAAABBBBBBBBBBBBBBBBB",
            responses=[
                FakeResponse({"errorId": 0, "taskId": "task-2"}),
                FakeResponse(
                    {"errorId": 0, "status": "ready", "solution": {"token": "ts-token"}}
                ),
            ],
        )
        self.assertEqual(solver.solve_hcaptcha(), "ts-token")
        self.assertEqual(
            solver.http_client.calls[0]["json"]["task"]["type"],
            "AntiTurnstileTaskProxyLess",
        )

    def test_create_task_error(self):
        solver = make_solver(
            responses=[
                FakeResponse(
                    {
                        "errorId": 1,
                        "errorCode": "ERROR_ZERO_BALANCE",
                        "errorDescription": "insufficient balance",
                    }
                )
            ]
        )
        self.assertIsNone(solver.solve_hcaptcha())

    def test_task_error_while_polling(self):
        solver = make_solver(
            responses=[
                FakeResponse({"errorId": 0, "taskId": "task-3"}),
                FakeResponse(
                    {
                        "errorId": 1,
                        "errorCode": "ERROR_TASK_TIMEOUT",
                        "errorDescription": "timeout",
                    }
                ),
            ]
        )
        self.assertIsNone(solver.solve_hcaptcha())

    def test_timeout(self):
        solver = make_solver(
            timeout=0,
            responses=[FakeResponse({"errorId": 0, "taskId": "task-4"})],
        )
        self.assertIsNone(solver.solve_hcaptcha())

    def test_processing_status_is_polled(self):
        solver = make_solver(
            responses=[
                FakeResponse({"errorId": 0, "taskId": "task-5"}),
                FakeResponse({"errorId": 0, "status": "processing"}),
                FakeResponse(
                    {"errorId": 0, "status": "ready", "solution": {"token": "tok"}}
                ),
            ]
        )
        self.assertEqual(solver.solve_hcaptcha(), "tok")
        self.assertEqual(len(solver.http_client.calls), 3)


class CapSolverPayloadTests(unittest.TestCase):
    def test_recaptcha_v3_payload_includes_page_action(self):
        solver = make_solver(sitekey="6Lc1234567890", page_action="login")
        task = solver.build_capsolver_task("recaptcha", "6Lc1234567890", "https://example.com")
        self.assertEqual(task["type"], "ReCaptchaV3TaskProxyLess")
        self.assertEqual(task["pageAction"], "login")

    def test_hcaptcha_payload_has_no_page_action(self):
        solver = make_solver()
        task = solver.build_capsolver_task("hcaptcha", "site", "https://example.com")
        self.assertNotIn("pageAction", task)

    def test_unknown_task_type_returns_none(self):
        solver = make_solver()
        self.assertIsNone(solver.build_capsolver_task("geetest", "site", "https://x"))

    def test_transient_network_error_is_retried(self):
        class FlakyClient(FakeHTTPClient):
            def post(self, url, data=None, json=None, params=None, timeout=None):
                if not self.responses:
                    raise AssertionError("unexpected request")
                item = self.responses.pop(0)
                if isinstance(item, Exception):
                    self.calls.append({"url": url, "json": json, "data": data, "params": params})
                    raise item
                self.calls.append({"url": url, "json": json, "data": data, "params": params})
                return item

        solver = make_solver(
            responses=[
                FakeResponse({"errorId": 0, "taskId": "t-flaky"}),
                RuntimeError("connection reset"),
                FakeResponse(
                    {"errorId": 0, "status": "ready", "solution": {"token": "tok"}}
                ),
            ],
            max_transient_errors=3,
        )
        solver._http_client = FlakyClient(solver._http_client.responses)
        self.assertEqual(solver.solve_hcaptcha(), "tok")

    def test_transient_errors_are_bounded(self):
        class DownClient(FakeHTTPClient):
            def post(self, url, data=None, json=None, params=None, timeout=None):
                self.calls.append({"url": url, "json": json})
                if url.endswith("getTaskResult"):
                    raise RuntimeError("upstream down")
                return FakeResponse({"errorId": 0, "taskId": "t-down"})

        solver = make_solver(max_transient_errors=2)
        solver._http_client = DownClient([])
        self.assertIsNone(solver.solve_hcaptcha())
        # createTask + one real poll + two retries
        self.assertEqual(len(solver.http_client.calls), 4)

    def test_task_extra_is_merged_but_cannot_override_mandatory_fields(self):
        solver = make_solver(task_extra={"isInvisible": True, "type": "HACKED", "websiteKey": "x"})
        task = solver.build_capsolver_task("hcaptcha", "real-sitekey", "https://example.com")
        self.assertTrue(task["isInvisible"])
        self.assertEqual(task["type"], "HCaptchaTaskProxyLess")
        self.assertEqual(task["websiteKey"], "real-sitekey")

    def test_invalid_task_extra_json_is_ignored(self):
        os.environ["CAPTCHA_TASK_EXTRA"] = "{not valid json"
        try:
            solver = CaptchaSolver(service="capsolver", api_key="k", sitekey="s")
            self.addCleanup(solver.close)
            self.assertEqual(solver.task_extra, {})
        finally:
            os.environ.pop("CAPTCHA_TASK_EXTRA", None)

    def test_task_extra_from_environment(self):
        os.environ["CAPTCHA_TASK_EXTRA"] = '{"isInvisible": true}'
        try:
            solver = CaptchaSolver(service="capsolver", api_key="k", sitekey="s")
            self.addCleanup(solver.close)
            self.assertEqual(solver.task_extra, {"isInvisible": True})
        finally:
            os.environ.pop("CAPTCHA_TASK_EXTRA", None)

    def test_api_base_override(self):
        solver = make_solver(api_base="http://127.0.0.1:9999/")
        self.assertEqual(solver.capsolver_api_base, "http://127.0.0.1:9999")


class TwoCaptchaTests(unittest.TestCase):
    def test_successful_solve(self):
        solver = make_solver(
            service="2captcha",
            responses=[
                FakeResponse({"status": 1, "request": "captcha-id"}),
                FakeResponse({"status": 1, "request": "2c-token"}),
            ],
        )
        self.assertEqual(solver.solve_hcaptcha(), "2c-token")
        self.assertEqual(
            solver.http_client.calls[0]["data"]["method"], "hcaptcha"
        )

    def test_recaptcha_uses_userrecaptcha_with_version_and_action(self):
        solver = make_solver(
            service="2captcha",
            sitekey="6Lc1234567890",
            page_action="login",
            responses=[
                FakeResponse({"status": 1, "request": "captcha-id"}),
                FakeResponse({"status": 1, "request": "2c-token"}),
            ],
        )
        self.assertEqual(solver.solve_hcaptcha(), "2c-token")
        submit = solver.http_client.calls[0]["data"]
        self.assertEqual(submit["method"], "userrecaptcha")
        self.assertEqual(submit["version"], "v3")
        self.assertEqual(submit["action"], "login")

    def test_submit_error(self):
        solver = make_solver(
            service="2captcha",
            responses=[FakeResponse({"status": 0, "request": "bad key"})],
        )
        self.assertIsNone(solver.solve_hcaptcha())


class TaskApiServiceTests(unittest.TestCase):
    def test_anticaptcha_success(self):
        solver = make_solver(
            service="anticaptcha",
            responses=[
                FakeResponse({"errorId": 0, "taskId": "ac-task"}),
                FakeResponse(
                    {
                        "errorId": 0,
                        "status": "ready",
                        "solution": {"gRecaptchaResponse": "ac-token"},
                    }
                ),
            ],
        )
        self.assertEqual(solver.solve_hcaptcha(), "ac-token")
        self.assertEqual(
            solver.http_client.calls[0]["url"],
            "https://api.anti-captcha.com/createTask",
        )

    def test_capmonster_success(self):
        solver = make_solver(
            service="capmonster",
            responses=[
                FakeResponse({"errorId": 0, "taskId": "cm-task"}),
                FakeResponse(
                    {
                        "errorId": 0,
                        "status": "ready",
                        "solution": {"gRecaptchaResponse": "cm-token"},
                    }
                ),
            ],
        )
        self.assertEqual(solver.solve_hcaptcha(), "cm-token")
        self.assertEqual(
            solver.http_client.calls[0]["url"],
            "https://api.capmonster.cloud/createTask",
        )


class DisabledSolverTests(unittest.TestCase):
    def test_not_configured_returns_none(self):
        solver = CaptchaSolver()
        self.assertFalse(solver.is_enabled())
        self.assertIsNone(solver.solve_hcaptcha())

    def test_unknown_service_returns_none(self):
        solver = make_solver(service="unknown-service")
        self.assertIsNone(solver.solve_hcaptcha())


class FactoryTests(unittest.TestCase):
    def setUp(self):
        captcha_solver.reset_solver_cache()

    def tearDown(self):
        captcha_solver.reset_solver_cache()

    def test_build_solver_from_environment(self):
        import os

        os.environ["CAPTCHA_SERVICE"] = "capsolver"
        os.environ["CAPSOLVER_API_KEY"] = "key-123"
        os.environ["SHEERID_CAPTCHA_SITEKEY"] = "site-123"
        try:
            solver = captcha_solver.build_solver("spotify")
            self.assertEqual(solver.service, "capsolver")
            self.assertEqual(solver.api_key, "key-123")
            self.assertEqual(solver.sitekey, "site-123")
            self.assertTrue(solver.is_enabled())
        finally:
            os.environ.pop("CAPTCHA_SERVICE", None)
            os.environ.pop("CAPSOLVER_API_KEY", None)
            os.environ.pop("SHEERID_CAPTCHA_SITEKEY", None)

    def test_solver_cache_returns_same_instance(self):
        first = captcha_solver.get_solver("one")
        second = captcha_solver.get_solver("one")
        self.assertIs(first, second)
        other = captcha_solver.get_solver("k12")
        self.assertIsNot(first, other)


if __name__ == "__main__":
    unittest.main()