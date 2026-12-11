"""Tests for the temporary inbox that finishes SheerID's email loop."""
import unittest
from unittest import mock

from utils import temp_email
from utils.sheerid_base import BaseSheerIDVerifier, SheerIDStepError

VERIFICATION_ID = "6b1872aa084e8d6f2a09343e"
PROGRAM_ID = "67c8c14f5f17a83b745e3f82"


class FakeResponse:
    def __init__(self, data):
        self._data = data

    def raise_for_status(self):
        return None

    def json(self):
        return self._data


class FakeClient:
    """Minimal stand-in for httpx.Client used by the Guerrilla Mail inbox."""

    def __init__(self, payloads):
        self.payloads = list(payloads)
        self.requests = []

    def get(self, url, params=None):
        self.requests.append(params or {})
        return FakeResponse(self.payloads.pop(0))


class TokenParsingTests(unittest.TestCase):
    def test_token_from_the_emailed_link(self):
        body = (
            "Verify your status: "
            "https://services.sheerid.com/verify/%s/?emailToken=98f7a6b5 "
            "Open this link to continue." % PROGRAM_ID
        )
        self.assertEqual(temp_email.extract_email_token(body), "98f7a6b5")

    def test_token_from_a_plain_code(self):
        self.assertEqual(
            temp_email.extract_email_token("Your SheerID code is 123456"),
            "123456",
        )

    def test_token_copied_alone(self):
        # A user may paste only the token, with no link around it.
        self.assertEqual(temp_email.extract_email_token("  98f7a6b5c4  "), "98f7a6b5c4")
        self.assertEqual(temp_email.extract_email_token("`98f7a6b5c4`"), "98f7a6b5c4")

    def test_no_token(self):
        self.assertIsNone(temp_email.extract_email_token("no code here"))
        self.assertIsNone(temp_email.extract_email_token(""))

    def test_full_link_is_kept_for_the_browser(self):
        body = (
            "<a href=\"https://services.sheerid.com/verify/%s/"
            "?verificationId=abc&amp;emailToken=98f7a6b5\">Verify</a>" % PROGRAM_ID
        )
        self.assertEqual(
            temp_email.extract_email_link(body),
            "https://services.sheerid.com/verify/%s/?verificationId=abc&emailToken=98f7a6b5"
            % PROGRAM_ID,
        )
        self.assertIsNone(temp_email.extract_email_link("no link here"))


class GuerrillaInboxTests(unittest.TestCase):
    def test_message_body_carries_the_token(self):
        client = FakeClient(
            [
                {
                    "count": "1",
                    "list": [
                        {
                            "mail_id": 2,
                            "mail_from": "verify@sheerid.com",
                            "mail_subject": "Complete your SheerID verification",
                            "mail_body": (
                                "Open https://services.sheerid.com/verify/%s/"
                                "?emailToken=abc123def456 to finish" % PROGRAM_ID
                            ),
                        }
                    ],
                }
            ]
        )
        inbox = temp_email.GuerrillaMailInbox("jordan.lee482@sharklasers.com", "sid", client)
        token = inbox.wait_for_token(timeout=1, interval=0)
        self.assertEqual(token, "abc123def456")
        # The browser needs the whole link, not only the token.
        self.assertTrue(inbox.last_link.endswith("?emailToken=abc123def456"))
        self.assertEqual(client.requests[0]["f"], "check_email")

    def test_short_excerpt_is_completed_from_the_full_message(self):
        client = FakeClient(
            [
                {
                    "count": "1",
                    "list": [
                        {
                            "mail_id": 7,
                            "mail_from": "verify@sheerid.com",
                            "mail_subject": "Complete your SheerID verification",
                            "mail_excerpt": "Open the link in this message...",
                        }
                    ],
                },
                {
                    "mail_id": 7,
                    "mail_body": (
                        "Open https://services.sheerid.com/verify/%s/"
                        "?emailToken=fedcba987 to finish" % PROGRAM_ID
                    ),
                },
            ]
        )
        inbox = temp_email.GuerrillaMailInbox("a@sharklasers.com", "sid", client)

        self.assertEqual(inbox.wait_for_token(timeout=1, interval=0), "fedcba987")
        self.assertEqual(client.requests[1]["f"], "fetch_email")
        self.assertEqual(client.requests[1]["email_id"], "7")

    def test_unrelated_mail_is_ignored(self):
        client = FakeClient(
            [
                {
                    "count": "1",
                    "list": [
                        {
                            "mail_id": 1,
                            "mail_from": "news@example.com",
                            "mail_subject": "Weekly news",
                            "mail_body": "Nothing to do with verification",
                        }
                    ],
                }
            ]
        )
        inbox = temp_email.GuerrillaMailInbox("a@sharklasers.com", "sid", client)
        self.assertIsNone(inbox.wait_for_token(timeout=0, interval=0))

    def test_wait_reports_progress_to_the_caller(self):
        client = FakeClient([{"count": "0", "list": []}, {"count": "0", "list": []}])
        inbox = temp_email.GuerrillaMailInbox("a@sharklasers.com", "sid", client)
        seen = []

        with mock.patch.object(temp_email, "WAIT_REPORT_SECONDS", 0):
            inbox.wait_for_token(
                timeout=0.05, interval=0.01, on_wait=lambda e, t: seen.append((e, t))
            )

        self.assertTrue(seen)
        self.assertEqual(seen[0][1], 0)

    def test_create_inbox_returns_none_when_disabled(self):
        with mock.patch.dict("os.environ", {"TEMP_EMAIL_ENABLED": "0"}):
            self.assertIsNone(temp_email.create_inbox("A", "B"))


class EmailLoopCompletionTests(unittest.TestCase):
    def _verifier(self):
        verifier = BaseSheerIDVerifier(
            verification_id=VERIFICATION_ID, program_id=PROGRAM_ID
        )
        verifier._new_attempt()
        verifier._http_client.close = lambda: None
        return verifier

    def test_emailed_token_is_submitted(self):
        verifier = self._verifier()
        verifier.inbox = mock.Mock()
        verifier.inbox.wait_for_token.return_value = "987654"
        calls = []

        def fake_request(method, url, body=None, timeout=None):
            calls.append((method, url, body))
            return (
                {"verificationId": VERIFICATION_ID, "currentStep": "docUpload", "errorIds": []},
                200,
            )

        verifier._request = fake_request
        data = verifier._complete_email_loop()
        self.assertEqual(data["currentStep"], "docUpload")
        self.assertEqual(calls, [
            (
                "POST",
                f"https://services.sheerid.com/rest/v2/verification/{VERIFICATION_ID}"
                "/step/emailLoop",
                {"emailToken": "987654"},
            )
        ])

    def test_closed_verification_stops_the_cancel_at_once(self):
        verifier = self._verifier()
        verifier.inbox = mock.Mock()
        verifier.inbox.wait_for_token.return_value = None
        verifier._verification_state = mock.Mock(
            return_value=(
                {
                    "verificationId": VERIFICATION_ID,
                    "currentStep": "error",
                    "errorIds": ["invalidStep"],
                },
                200,
            )
        )
        calls = []
        verifier._request = lambda *args, **kwargs: calls.append(args) or (
            {"currentStep": "error", "errorIds": ["invalidStep"]},
            400,
        )

        with self.assertRaises(SheerIDStepError):
            verifier._complete_email_loop()

        # One cancel, then the state read says error: no further attempts.
        self.assertEqual(len(calls), 1)

    def test_no_message_falls_back_to_the_cancel(self):
        verifier = self._verifier()
        verifier.inbox = mock.Mock()
        verifier.inbox.wait_for_token.return_value = None
        verifier._skip_email_loop = mock.Mock(return_value={"currentStep": "docUpload"})
        verifier._complete_email_loop()
        verifier._skip_email_loop.assert_called_once_with()

    def test_rejected_token_reports_the_reason(self):
        verifier = self._verifier()
        verifier.inbox = mock.Mock()
        verifier.inbox.wait_for_token.return_value = "000000"

        def fake_request(method, url, body=None, timeout=None):
            return (
                {
                    "verificationId": VERIFICATION_ID,
                    "currentStep": "error",
                    "errorIds": ["invalidEmailLoopToken"],
                },
                400,
            )

        verifier._request = fake_request
        with self.assertRaises(SheerIDStepError) as caught:
            verifier._complete_email_loop()
        self.assertIn("invalidEmailLoopToken", str(caught.exception))
        self.assertEqual(caught.exception.http_status, 400)

    def test_resend_reports_a_sent_email(self):
        verifier = self._verifier()
        verifier._request = lambda *args, **kwargs: ({"currentStep": "emailLoop"}, 204)
        self.assertEqual(verifier.resend_email_loop_token(), 204)

    def test_resend_reports_the_attempt_limit(self):
        verifier = self._verifier()
        verifier._request = lambda *args, **kwargs: (
            {"currentStep": "error", "errorIds": ["maxEmailLoopAttemptsExceeded"]},
            429,
        )
        self.assertEqual(verifier.resend_email_loop_token(), 429)

    def test_resend_uses_sheerids_retry_endpoint(self):
        verifier = self._verifier()
        calls = []

        def fake_request(method, url, body=None, timeout=None):
            calls.append((method, url))
            return ({"currentStep": "emailLoop"}, 204)

        verifier._request = fake_request
        verifier.resend_email_loop_token()
        self.assertEqual(
            calls,
            [
                (
                    "GET",
                    f"https://services.sheerid.com/rest/v2/verification/"
                    f"{VERIFICATION_ID}/step/emailLoop/retry",
                )
            ],
        )

    def test_collect_step_uses_the_inbox(self):
        verifier = self._verifier()
        verifier._email_submitted_now = False
        verifier._verification_state = lambda: (
            {"verificationId": VERIFICATION_ID, "currentStep": "collectStudentPersonalInfo", "errorIds": []},
            200,
        )
        verifier._request = lambda *args, **kwargs: (
            {"verificationId": VERIFICATION_ID, "currentStep": "emailLoop", "errorIds": []},
            200,
        )
        verifier._complete_email_loop = mock.Mock(
            return_value={"verificationId": VERIFICATION_ID, "currentStep": "docUpload"}
        )
        verifier._skip_email_loop = mock.Mock()

        data, _ = verifier.submit_collect_step("collectStudentPersonalInfo", {"firstName": "A"})

        self.assertEqual(data["currentStep"], "docUpload")
        verifier._complete_email_loop.assert_called_once_with()
        verifier._skip_email_loop.assert_not_called()

    def test_link_already_at_the_loop_still_cancels(self):
        verifier = self._verifier()
        verifier._verification_state = lambda: (
            {"verificationId": VERIFICATION_ID, "currentStep": "emailLoop", "errorIds": []},
            200,
        )
        verifier._skip_email_loop = mock.Mock(return_value={"currentStep": "docUpload"})
        verifier._complete_email_loop = mock.Mock()

        data, _ = verifier.submit_collect_step("collectStudentPersonalInfo", {"firstName": "A"})

        self.assertEqual(data["currentStep"], "docUpload")
        verifier._skip_email_loop.assert_called_once_with()
        verifier._complete_email_loop.assert_not_called()


if __name__ == "__main__":
    unittest.main()
