"""Spending and submission invariants; all transport and solver calls are mocked."""
import unittest
from unittest.mock import Mock

from utils.sheerid_base import BaseSheerIDVerifier


class AttemptTests(unittest.TestCase):
    def setUp(self):
        self.solver = Mock(service="capsolver", last_solve={"status": "solved"})
        self.solver.solve_hcaptcha.return_value = "generated-fixture"
        self.verifier = BaseSheerIDVerifier(captcha_solver=self.solver)
        self.addCleanup(self.verifier.close)
        self.rejection = {"currentStep": "collectStudentPersonalInfo", "errorIds": ["invalidCaptchaToken"]}
        self.verifier._send_request = Mock(return_value=(self.rejection, 400))

    def submit(self):
        body = {"metadata": self.verifier._prepare_captcha({}), **self.verifier._captcha_body_fields()}
        self.assertEqual(self.verifier._request("POST", "mock", body), (self.rejection, 400))
        self.verifier._send_request.assert_called_once()
        return self.verifier.describe_captcha_state()

    def test_manual_rejection_never_spends_or_reads_cached_solver_result(self):
        self.verifier.set_captcha_token("manual-fixture")
        state = self.submit()
        self.solver.solve_hcaptcha.assert_not_called()
        self.assertEqual(state["token_source"], "manual")
        self.assertEqual(state["solver_last_status"], "idle")
        self.assertFalse(state["captcha_accepted_by_sheerid"])

    def test_generated_token_rejection_stops_after_initial_task(self):
        state = self.submit()
        self.solver.solve_hcaptcha.assert_called_once()
        self.assertEqual(state["token_source"], "solver")
        self.assertFalse(state["retry_used"])
        with self.assertRaisesRegex(ValueError, "stopped"):
            self.verifier._captcha_body_fields()
        with self.assertRaisesRegex(ValueError, "stopped"):
            self.verifier._request("POST", "next-step")
        self.verifier._send_request.assert_called_once()

    def test_empty_result_cannot_start_another_paid_attempt(self):
        self.solver.solve_hcaptcha.return_value = None
        for _ in range(2):
            with self.assertRaisesRegex(ValueError, "CAPTCHA provider"):
                self.verifier._prepare_captcha({})
                self.verifier._captcha_body_fields()
        self.solver.solve_hcaptcha.assert_called_once()
        self.verifier._send_request.assert_not_called()

    def test_ambiguous_submission_cannot_replay_a_token(self):
        self.verifier._send_request.side_effect = TimeoutError
        self.verifier.set_captcha_token("manual-fixture")
        body = {"metadata": self.verifier._prepare_captcha({}), **self.verifier._captcha_body_fields()}
        with self.assertRaises(TimeoutError):
            self.verifier._request("POST", "mock", body)
        with self.assertRaisesRegex(ValueError, "not resubmitting"):
            self.verifier._request("POST", "mock", body)
        self.verifier._send_request.assert_called_once()
        self.solver.solve_hcaptcha.assert_not_called()

    def test_solver_timeout_is_not_a_sheerid_rejection(self):
        result = self.verifier._verification_failure("CAPTCHA provider timed out")
        self.assertFalse(result["captcha_rejected"])

    def test_confirmation_requires_an_explicit_valid_response(self):
        for response in [({}, 200), ({"currentStep": "success"}, 500),
                         ({"currentStep": "pending", "errorIds": ["badDocument"]}, 200)]:
            with self.subTest(response=response), self.assertRaises(Exception):
                self.verifier._send_request.return_value = response
                self.verifier._finish_submission("mock")
        for step in ["pending", "success"]:
            self.verifier._send_request.return_value = {"currentStep": step}, 200
            self.assertEqual(self.verifier._finish_submission("mock")["currentStep"], step)
