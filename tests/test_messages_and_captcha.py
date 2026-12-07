"""Tests for message templates and the CAPTCHA solver configuration logic."""
import unittest

import config
from utils import messages
from utils.captcha_solver import CaptchaSolver


class MessageTests(unittest.TestCase):
    def test_help_lists_all_user_commands(self):
        help_text = messages.get_help_message(is_admin=False)
        for command in (
            "/start",
            "/balance",
            "/qd",
            "/invite",
            "/use",
            "/verify ",
            "/verify2",
            "/verify3",
            "/verify4",
            "/verify5",
            "/verify6",
            "/getV4Code",
        ):
            self.assertIn(command, help_text)

    def test_help_admin_section_only_for_admins(self):
        self.assertIn("/addbalance", messages.get_help_message(is_admin=True))
        self.assertNotIn("/addbalance", messages.get_help_message(is_admin=False))

    def test_about_mentions_military(self):
        self.assertIn("Military", messages.get_about_message())
        self.assertIn("/verify6", messages.get_about_message())

    def test_welcome_message_referral_note(self):
        with_ref = messages.get_welcome_message("Alice", invited_by=True)
        without_ref = messages.get_welcome_message("Alice", invited_by=False)
        self.assertIn("invite link", with_ref)
        self.assertNotIn("invite link", without_ref)

    def test_insufficient_balance_message(self):
        msg = messages.get_insufficient_balance_message(0)
        self.assertIn("Insufficient credits", msg)
        self.assertIn("/qd", msg)

    def test_verify_usage_message_mentions_command_and_captcha(self):
        msg = messages.get_verify_usage_message("/verify3", "Spotify Student")
        self.assertIn("/verify3", msg)
        self.assertIn("captcha_token", msg)
        self.assertIn("Spotify Student", msg)


class CaptchaSolverTests(unittest.TestCase):
    def test_disabled_without_full_config(self):
        self.assertFalse(CaptchaSolver().is_enabled())
        self.assertFalse(CaptchaSolver(service="2captcha", api_key="k").is_enabled())
        self.assertFalse(CaptchaSolver(service="2captcha", sitekey="s").is_enabled())

    def test_enabled_with_full_config(self):
        solver = CaptchaSolver(
            service="2captcha", api_key="key", sitekey="site", page_url="https://x/"
        )
        self.assertTrue(solver.is_enabled())
        solver.close()

    def test_solve_returns_none_when_disabled(self):
        solver = CaptchaSolver()
        self.assertIsNone(solver.solve_hcaptcha())
        solver.close()

    def test_closed_solver_rejects_client_access(self):
        solver = CaptchaSolver()
        solver.close()
        with self.assertRaises(RuntimeError):
            _ = solver.http_client

    def test_config_defaults(self):
        self.assertTrue(config.SHEERID_CAPTCHA_PAGE_URL.startswith("https://"))
        self.assertGreaterEqual(config.CAPTCHA_SOLVE_TIMEOUT, 1)


if __name__ == "__main__":
    unittest.main()
