"""Tests for /verify7: a user-owned email inbox finishes the SheerID step."""
import asyncio
import queue
import unittest
from unittest import mock

from handlers import manual_email_commands as manual


class FakeMessage:
    def __init__(self):
        self.replies = []
        self.edits = []

    async def reply_text(self, text, parse_mode=None):
        self.replies.append(text)
        return self

    async def edit_text(self, text, parse_mode=None):
        self.edits.append(text)
        return self


class FakeChat:
    id = 555
    type = "private"


class FakeUser:
    def __init__(self, user_id=100):
        self.id = user_id


class FakeUpdate:
    def __init__(self, user_id=100, text=""):
        self.effective_user = FakeUser(user_id)
        self.effective_chat = FakeChat()
        self.message = FakeMessage()
        self.message.text = text


class FakeBot:
    def __init__(self):
        self.sent = []
        self.messages = []

    async def send_message(self, chat_id, text):
        self.sent.append(text)
        message = FakeMessage()
        self.messages.append(message)
        return message


class FakeContext:
    def __init__(self, args=None):
        self.args = args or []
        self.bot = FakeBot()


class FakeDB:
    def __init__(self, balance=10):
        self.balance = balance
        self.deduct_calls = 0
        self.refund_calls = 0
        self.verification_records = []

    def is_user_blocked(self, user_id):
        return False

    def user_exists(self, user_id):
        return True

    def get_user(self, user_id):
        return {"user_id": user_id, "balance": self.balance}

    def deduct_balance(self, user_id, amount):
        self.deduct_calls += 1
        self.balance -= amount
        return True

    def add_balance(self, user_id, amount):
        self.refund_calls += 1
        self.balance += amount
        return True

    def add_verification(self, user_id, vtype, url, status, result, verification_id=""):
        self.verification_records.append(
            {"type": vtype, "url": url, "status": status, "verification_id": verification_id}
        )
        return True


class FakeVerifier:
    """Stand-in for one.sheerid_verifier.SheerIDVerifier."""

    result = {"success": True, "pending": True, "message": "ok"}
    seen = None
    created = 0
    ask_code = False
    email_loop_preexisting = False
    email_loop_address = ""

    def __init__(self, verification_id):
        type(self).created += 1
        self.verification_id = verification_id
        self.email_token_provider = None
        self.inbox = None

    @staticmethod
    def parse_verification_id(url):
        return url.split("verificationId=")[1].split("&")[0]

    @staticmethod
    def link_problem(verification_id):
        return None

    @staticmethod
    def link_step(verification_id):
        return ""

    def verify(self, first_name=None, last_name=None, email=None, **kwargs):
        type(self).seen = {
            "first_name": first_name,
            "last_name": last_name,
            "email": email,
        }
        if self.email_token_provider is not None and type(self).ask_code:
            type(self).seen["code"] = self.email_token_provider()
            type(self).seen["asked"] = True
        return dict(type(self).result)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def check_problem(self, allow_email_loop=False):
        return None

    def check_step(self):
        return ""

    def open_browser(self, headless=False):
        return True


URL = "https://services.sheerid.com/verify/abc/?verificationId=cafe1234"


class AddressTests(unittest.TestCase):
    def test_domain_only_is_completed_from_the_name(self):
        self.assertEqual(
            manual.build_address("@soma.edu.pl", "Alina", "Trak"),
            "alina.trak@soma.edu.pl",
        )

    def test_full_address_is_kept(self):
        self.assertEqual(
            manual.build_address("Alina.Trak@campus.agp.edu.pl", "A", "T"),
            "alina.trak@campus.agp.edu.pl",
        )

    def test_broken_address_is_refused(self):
        self.assertIsNone(manual.build_address("alina.trak", "Alina", "Trak"))
        self.assertIsNone(manual.build_address("@soma", "Alina", "Trak"))

    def test_domain_only_needs_a_name(self):
        self.assertIsNone(manual.build_address("@soma.edu.pl", "", ""))


class DetailsTests(unittest.TestCase):
    def test_name_first(self):
        details = manual.parse_details("Alina Trak | alina.trak@campus.agp.edu.pl")
        self.assertEqual(details["first_name"], "Alina")
        self.assertEqual(details["last_name"], "Trak")
        self.assertEqual(details["email"], "alina.trak@campus.agp.edu.pl")

    def test_email_first(self):
        details = manual.parse_details("alina.trak@campus.agp.edu.pl | Alina Trak")
        self.assertEqual(details["first_name"], "Alina")

    def test_email_alone_gets_a_name(self):
        details = manual.parse_details("alina.trak@campus.agp.edu.pl")
        self.assertEqual(details["email"], "alina.trak@campus.agp.edu.pl")
        self.assertTrue(details["last_name"])

    def test_name_and_domain_build_the_address(self):
        details = manual.parse_details("Alina Trak | @soma.edu.pl")
        self.assertEqual(details["email"], "alina.trak@soma.edu.pl")

    def test_text_without_an_address_is_refused(self):
        self.assertIsNone(manual.parse_details("Alina Trak"))


class AutoRequestTests(unittest.TestCase):
    def test_the_auto_word_is_recognised(self):
        self.assertTrue(manual.is_auto_request("auto"))
        self.assertTrue(manual.is_auto_request("تلقائي"))
        self.assertFalse(manual.is_auto_request("a.b@soma.edu.pl"))


class CodeTests(unittest.TestCase):
    def test_plain_code_is_read(self):
        self.assertEqual(manual._code_from_text("123456"), "123456")

    def test_link_token_is_read(self):
        self.assertEqual(
            manual._code_from_text(
                "Open https://services.sheerid.com/verify/abc/?emailToken=fedcba987"
            ),
            "fedcba987",
        )

    def test_other_text_is_refused(self):
        self.assertIsNone(manual._code_from_text("hello there"))

    def test_cancel_removes_the_session(self):
        manual._sessions.clear()
        box = queue.Queue(maxsize=1)
        manual._sessions[100] = {"awaiting": "code", "code_queue": box}

        asyncio.run(
            manual.manual_email_reply(FakeUpdate(text="cancel"), FakeContext(), FakeDB())
        )

        self.assertNotIn(100, manual._sessions)
        self.assertEqual(box.get_nowait(), "")


class Verify7CommandTests(unittest.TestCase):
    def setUp(self):
        manual._sessions.clear()
        FakeVerifier.created = 0
        # No network: the real pre-check asks SheerID about the link.
        patcher = mock.patch.object(manual.OneVerifier, "check_problem", return_value=None)
        patcher.start()
        self.addCleanup(patcher.stop)
        step = mock.patch.object(manual.OneVerifier, "check_step", return_value="")
        step.start()
        self.addCleanup(step.stop)

    def _session(self):
        return {"url": URL, "verification_id": "cafe1234", "chat_id": 555, "awaiting": None}

    def test_the_link_is_accepted_and_the_details_are_asked(self):
        update = FakeUpdate()
        asyncio.run(manual.verify7_command(update, FakeContext([URL]), FakeDB()))

        session = manual._sessions[100]
        self.assertEqual(session["awaiting"], "details")
        self.assertEqual(session["verification_id"], "cafe1234")
        # The bot offers one name, so the user only has to make the address.
        self.assertTrue(session["name"]["first_name"])
        self.assertIn(session["name"]["first_name"], update.message.replies[0])

    def test_no_sheerid_request_is_made_before_the_browser_opens(self):
        update = FakeUpdate()
        with mock.patch.object(
            manual.OneVerifier, "check_problem"
        ) as problem, mock.patch.object(manual.OneVerifier, "check_step") as step:
            asyncio.run(manual.verify7_command(update, FakeContext([URL]), FakeDB()))

        problem.assert_not_called()
        step.assert_not_called()

    def test_no_credit_is_taken_before_the_details(self):
        db = FakeDB()
        asyncio.run(manual.verify7_command(FakeUpdate(), FakeContext([URL]), db))

        self.assertEqual(db.deduct_calls, 0)

    def test_the_link_is_checked_in_the_worker_after_the_browser(self):
        db = FakeDB()
        asyncio.run(manual.verify7_command(FakeUpdate(), FakeContext([URL]), db))

        self.assertEqual(db.deduct_calls, 0)
        self.assertIn(100, manual._sessions)

    def test_a_new_run_waits_while_a_code_is_asked(self):
        manual._sessions[100] = {"awaiting": "code", "code_queue": queue.Queue(maxsize=1)}
        update = FakeUpdate()
        db = FakeDB()

        asyncio.run(manual.verify7_command(update, FakeContext([URL]), db))

        self.assertEqual(db.deduct_calls, 0)
        self.assertIn("waiting for the SheerID code", update.message.replies[0])

    def test_auto_uses_the_bot_mailbox_and_asks_no_code(self):
        class Inbox:
            address = "bot.mailbox@sharklasers.com"

        class AutoVerifier(FakeVerifier):
            ask_code = True

        context = FakeContext()
        with mock.patch.object(manual, "OneVerifier", AutoVerifier):
            with mock.patch.object(
                manual.temp_email, "create_inbox", return_value=Inbox()
            ):
                asyncio.run(
                    manual._run(
                        FakeUpdate(),
                        context,
                        FakeDB(),
                        self._session(),
                        {
                            "first_name": "Alina",
                            "last_name": "Trak",
                            "email": "",
                            "auto": True,
                        },
                    )
                )

        self.assertEqual(AutoVerifier.seen["email"], "bot.mailbox@sharklasers.com")
        self.assertNotIn("code", AutoVerifier.seen)
        self.assertIn("temporary inbox", context.bot.sent[0])

    def test_a_missing_bot_mailbox_refunds(self):
        db = FakeDB()
        with mock.patch.object(manual, "OneVerifier", FakeVerifier):
            with mock.patch.object(manual.temp_email, "create_inbox", return_value=None):
                asyncio.run(
                    manual._run(
                        FakeUpdate(),
                        FakeContext(),
                        db,
                        self._session(),
                        {
                            "first_name": "A",
                            "last_name": "T",
                            "email": "",
                            "auto": True,
                        },
                    )
                )

        self.assertEqual(db.balance, 10)
        self.assertEqual(db.refund_calls, 1)

    def test_the_limit_of_open_code_questions_is_respected(self):
        other = 200
        manual._sessions[other] = {"awaiting": "code", "code_queue": None}
        update = FakeUpdate()
        db = FakeDB()

        with mock.patch.object(manual, "MAX_WAITING", 1):
            asyncio.run(manual.verify7_command(update, FakeContext([URL]), db))

        self.assertEqual(db.deduct_calls, 0)
        self.assertIn("limit", update.message.replies[0])

    def test_low_balance_is_refused(self):
        db = FakeDB(balance=1)
        asyncio.run(manual.verify7_command(FakeUpdate(), FakeContext([URL]), db))

        self.assertEqual(db.deduct_calls, 0)


class RunTests(unittest.TestCase):
    def setUp(self):
        manual._sessions.clear()
        FakeVerifier.created = 0
        FakeVerifier.seen = None
        FakeVerifier.ask_code = False
        FakeVerifier.email_loop_preexisting = False
        FakeVerifier.email_loop_address = ""
        self.addCleanup(setattr, FakeVerifier, "ask_code", False)

    def _session(self):
        return {"url": URL, "verification_id": "cafe1234", "chat_id": 555, "awaiting": None}

    def test_success_takes_two_credits(self):
        db = FakeDB()
        with mock.patch.object(manual, "OneVerifier", FakeVerifier):
            asyncio.run(
                manual._run(
                    FakeUpdate(),
                    FakeContext(),
                    db,
                    self._session(),
                    {"first_name": "Alina", "last_name": "Trak", "email": "a@b.edu.pl"},
                )
            )

        self.assertEqual(db.balance, 8)
        self.assertEqual(db.refund_calls, 0)
        self.assertEqual(db.verification_records[0]["type"], "gemini_one_pro")
        self.assertEqual(FakeVerifier.seen["email"], "a@b.edu.pl")

    def test_failure_refunds(self):
        class Failing(FakeVerifier):
            result = {
                "success": False,
                "message": "SheerID rejected the code",
                "step_error": {
                    "step": "Email loop code",
                    "http_status": 400,
                    "error_ids": ["invalidStep"],
                    "current_step": "error",
                    "system_error_message": "can not perform step",
                    "body_excerpt": "",
                },
            }

        db = FakeDB()
        with mock.patch.object(manual, "OneVerifier", Failing):
            asyncio.run(
                manual._run(
                    FakeUpdate(),
                    FakeContext(),
                    db,
                    self._session(),
                    {"first_name": "Alina", "last_name": "Trak", "email": "a@b.edu.pl"},
                )
            )

        self.assertEqual(db.balance, 10)
        self.assertEqual(db.refund_calls, 1)

    def test_the_user_code_reaches_the_verifier(self):
        class CodeVerifier(FakeVerifier):
            ask_code = True

        db = FakeDB()
        update = FakeUpdate()
        context = FakeContext()
        session = self._session()

        async def scenario():
            task = asyncio.create_task(
                manual._run(
                    update,
                    context,
                    db,
                    session,
                    {"first_name": "Alina", "last_name": "Trak", "email": "a@b.edu.pl"},
                )
            )
            # The worker blocks on the queue until the user answers.
            for _ in range(500):
                await asyncio.sleep(0.01)
                if session.get("code_queue") is not None:
                    break
            self.assertIsNotNone(session.get("code_queue"))
            session["code_queue"].put("123456")
            await task

        with mock.patch.object(manual, "OneVerifier", CodeVerifier):
            asyncio.run(scenario())

        self.assertEqual(CodeVerifier.seen["code"], "123456")
        self.assertEqual(db.balance, 8)
        self.assertIn("a@b.edu.pl", context.bot.sent[0])
        self.assertIn("a@b.edu.pl", context.bot.sent[1])
        self.assertIn("SheerID sent its code", context.bot.sent[1])

    def test_an_old_link_says_where_its_code_went(self):
        """A link already at the email step keeps its earlier address."""

        class OldLoopVerifier(FakeVerifier):
            ask_code = True
            email_loop_preexisting = True
            email_loop_address = "old.student@soma.edu.pl"

        context = FakeContext()
        session = self._session()

        async def scenario():
            task = asyncio.create_task(
                manual._run(
                    FakeUpdate(),
                    context,
                    FakeDB(),
                    session,
                    {"first_name": "Alina", "last_name": "Trak", "email": "a@b.edu.pl"},
                )
            )
            for _ in range(500):
                await asyncio.sleep(0.01)
                if session.get("code_queue") is not None:
                    break
            session["code_queue"].put("123456")
            await task

        with mock.patch.object(manual, "OneVerifier", OldLoopVerifier):
            asyncio.run(scenario())

        self.assertIn("old.student@soma.edu.pl", context.bot.sent[1])
        self.assertIn("Resend email", context.bot.sent[1])

    def test_a_link_without_codes_left_stops_the_wait(self):
        """SheerID's 429 means no more mail; waiting longer is pointless."""

        class NoCodeVerifier(FakeVerifier):
            ask_code = True

            def resend_email_loop_token(self):
                return 429

            def verify(self, **kwargs):
                self.email_token_provider()
                raise RuntimeError("the SheerID email code was not received")

        db = FakeDB()
        context = FakeContext()
        update = FakeUpdate()

        with mock.patch.object(manual, "OneVerifier", NoCodeVerifier):
            with mock.patch.object(manual, "CODE_WAIT_SECONDS", 1):
                with mock.patch.object(manual, "RESEND_AFTER_SECONDS", 0):
                    asyncio.run(
                        manual._run(
                            update,
                            context,
                            db,
                            self._session(),
                            {
                                "first_name": "Alina",
                                "last_name": "Trak",
                                "email": "a@b.edu.pl",
                            },
                        )
                    )

        edits = [line for message in context.bot.messages for line in message.edits]
        self.assertTrue(any(manual.RESEND_LIMIT in line for line in edits), edits)
        self.assertEqual(db.balance, 10)

    def test_the_open_question_is_back_when_the_code_is_asked(self):
        """The details reply removes the session; the code reply still needs it."""

        class CodeVerifier(FakeVerifier):
            ask_code = True

        db = FakeDB()
        context = FakeContext()
        session = self._session()
        update = FakeUpdate()
        registered = []

        async def scenario():
            task = asyncio.create_task(
                manual._run(
                    update,
                    context,
                    db,
                    session,
                    {"first_name": "Alina", "last_name": "Trak", "email": "a@b.edu.pl"},
                )
            )
            for _ in range(500):
                await asyncio.sleep(0.01)
                if 100 in manual._sessions:
                    break
            registered.append(manual._sessions.get(100, {}).get("awaiting"))
            # The user answers through Telegram, not through the queue.
            await manual.manual_email_reply(
                FakeUpdate(text="185382"), context, db
            )
            await task

        with mock.patch.object(manual, "OneVerifier", CodeVerifier):
            asyncio.run(scenario())

        self.assertEqual(registered, ["code"])
        self.assertEqual(CodeVerifier.seen["code"], "185382")
        self.assertNotIn(100, manual._sessions)
        self.assertEqual(db.balance, 8)


class DetailsReplyTests(unittest.TestCase):
    def setUp(self):
        manual._sessions.clear()

    def test_details_start_the_run_without_a_second_charge(self):
        started = {}

        async def fake_run(update, context, db, session, details):
            started.update(details)

        manual._sessions[100] = {
            "url": URL,
            "verification_id": "cafe1234",
            "chat_id": 555,
            "awaiting": "details",
            "code_queue": None,
        }
        update = FakeUpdate(text="Alina Trak | alina.trak@campus.agp.edu.pl")

        async def scenario():
            with mock.patch.object(manual, "_run", fake_run):
                await manual.manual_email_reply(update, FakeContext(), FakeDB())
                await asyncio.sleep(0)

        asyncio.run(scenario())

        self.assertEqual(started["email"], "alina.trak@campus.agp.edu.pl")
        self.assertNotIn(100, manual._sessions)

    def _session(self):
        return {
            "url": URL,
            "verification_id": "cafe1234",
            "chat_id": 555,
            "awaiting": "details",
            "code_queue": None,
            "name": {"first_name": "Alina", "last_name": "Trak"},
        }

    def _details_sent(self, text):
        started = {}

        async def fake_run(update, context, db, session, details):
            started.update(details)

        manual._sessions[100] = self._session()
        update = FakeUpdate(text=text)

        async def scenario():
            with mock.patch.object(manual, "_run", fake_run):
                await manual.manual_email_reply(update, FakeContext(), FakeDB())
                await asyncio.sleep(0)

        asyncio.run(scenario())
        return started

    def test_the_offered_name_is_used_for_an_address_alone(self):
        started = self._details_sent("new.student@soma.edu.pl")

        self.assertEqual(started["first_name"], "Alina")
        self.assertEqual(started["last_name"], "Trak")
        self.assertEqual(started["email"], "new.student@soma.edu.pl")

    def test_the_offered_name_builds_a_domain_only_address(self):
        started = self._details_sent("@soma.edu.pl")

        self.assertEqual(started["email"], "alina.trak@soma.edu.pl")

    def test_the_user_name_replaces_the_offered_name(self):
        started = self._details_sent("Omar Said | omar.said@soma.edu.pl")

        self.assertEqual(started["first_name"], "Omar")
        self.assertEqual(started["last_name"], "Said")

    def test_any_address_is_accepted(self):
        started = {}

        async def fake_run(update, context, db, session, details):
            started.update(details)

        manual._sessions[100] = self._session()
        update = FakeUpdate(text="garori.marworth@soma.edu.pl")

        async def scenario():
            with mock.patch.object(manual, "_run", fake_run):
                await manual.manual_email_reply(update, FakeContext(), FakeDB())
                await asyncio.sleep(0)

        asyncio.run(scenario())

        self.assertEqual(started["email"], "garori.marworth@soma.edu.pl")
        self.assertNotIn(100, manual._sessions)

    def test_a_message_without_a_session_is_ignored(self):
        update = FakeUpdate(text="hello")

        asyncio.run(manual.manual_email_reply(update, FakeContext(), FakeDB()))

        self.assertEqual(update.message.replies, [])


if __name__ == "__main__":
    unittest.main()
