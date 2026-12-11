"""Tests for user command handlers (fakes, no Telegram/network)."""
import asyncio
import unittest

from handlers.user_commands import (
    checkin_command,
    history_command,
    start_command,
    use_command,
)


class FakeMessage:
    def __init__(self):
        self.replies = []

    async def reply_text(self, text, parse_mode=None, reply_markup=None):
        self.replies.append(text)
        self.last_reply_markup = reply_markup
        return self


class FakeUser:
    def __init__(self, user_id=100, username="tester", full_name="Test Er"):
        self.id = user_id
        self.username = username
        self.full_name = full_name


class FakeUpdate:
    def __init__(self, user_id=100):
        self.effective_user = FakeUser(user_id)
        self.effective_chat = None  # private chat
        self.message = FakeMessage()


class FakeContext:
    def __init__(self, args):
        self.args = args


class FakeDB:
    def __init__(
        self,
        exists_ids=(),
        balance=5,
        can_checkin=True,
        checkin_ok=True,
        key_result=None,
    ):
        self.exists_ids = set(exists_ids)
        self.balance = balance
        self._can_checkin = can_checkin
        self._checkin_ok = checkin_ok
        self.created = []
        self.profile_updates = []
        self.key_result = key_result
        self.verifications = []

    def user_exists(self, user_id):
        return user_id in self.exists_ids or any(c[0] == user_id for c in self.created)

    def create_user(self, user_id, username, full_name, invited_by=None):
        self.created.append((user_id, username, full_name, invited_by))
        return True

    def update_user_profile(self, user_id, username, full_name):
        self.profile_updates.append((user_id, username, full_name))
        return True

    def is_user_blocked(self, user_id):
        return False

    def can_checkin(self, user_id):
        return self._can_checkin

    def checkin(self, user_id):
        return self._checkin_ok

    def get_user(self, user_id):
        return {"user_id": user_id, "balance": self.balance}

    def use_card_key(self, key_code, user_id):
        return self.key_result

    def get_user_verifications(self, user_id):
        return list(self.verifications)


class StartCommandTests(unittest.TestCase):
    def test_new_user_gets_welcome(self):
        update = FakeUpdate()
        db = FakeDB()
        asyncio.run(start_command(update, FakeContext([]), db))
        self.assertEqual(len(db.created), 1)
        self.assertIsNone(db.created[0][3])
        self.assertTrue(any("Welcome" in t for t in update.message.replies))

    def test_self_referral_is_ignored(self):
        """Regression: /start <own_id> must not pass an inviter."""
        update = FakeUpdate(user_id=100)
        db = FakeDB()
        asyncio.run(start_command(update, FakeContext(["100"]), db))
        self.assertIsNone(db.created[0][3])

    def test_unknown_inviter_is_ignored(self):
        update = FakeUpdate(user_id=100)
        db = FakeDB()
        asyncio.run(start_command(update, FakeContext(["999"]), db))
        self.assertIsNone(db.created[0][3])

    def test_valid_inviter_is_recorded(self):
        update = FakeUpdate(user_id=100)
        db = FakeDB(exists_ids={50})  # only the inviter exists
        asyncio.run(start_command(update, FakeContext(["50"]), db))
        self.assertEqual(db.created[0][3], 50)
        self.assertTrue(any("invite link" in t for t in update.message.replies))

    def test_existing_user_updates_profile(self):
        update = FakeUpdate(user_id=100)
        db = FakeDB(exists_ids={100})
        asyncio.run(start_command(update, FakeContext([]), db))
        self.assertEqual(db.created, [])
        self.assertEqual(len(db.profile_updates), 1)
        self.assertTrue(any("Welcome back" in t for t in update.message.replies))

    def test_invalid_inviter_arg_is_ignored(self):
        update = FakeUpdate(user_id=100)
        db = FakeDB()
        asyncio.run(start_command(update, FakeContext(["not-a-number"]), db))
        self.assertIsNone(db.created[0][3])


class CheckinCommandTests(unittest.TestCase):
    def test_checkin_success(self):
        update = FakeUpdate()
        db = FakeDB(exists_ids={100})
        asyncio.run(checkin_command(update, FakeContext([]), db))
        self.assertTrue(any("Check-in successful" in t for t in update.message.replies))

    def test_checkin_already_done(self):
        update = FakeUpdate()
        db = FakeDB(exists_ids={100}, can_checkin=False)
        asyncio.run(checkin_command(update, FakeContext([]), db))
        self.assertTrue(
            any("already checked in" in t for t in update.message.replies)
        )

    def test_checkin_update_without_rowchange_reports_failure(self):
        """Regression: a no-op check-in UPDATE must not look successful."""
        update = FakeUpdate()
        db = FakeDB(exists_ids={100}, checkin_ok=False)
        asyncio.run(checkin_command(update, FakeContext([]), db))
        self.assertTrue(
            any("already checked in" in t for t in update.message.replies)
        )


class UseCommandTests(unittest.TestCase):
    def _run(self, db, args):
        update = FakeUpdate()
        asyncio.run(use_command(update, FakeContext(args), db))
        return update

    def test_missing_argument_shows_usage(self):
        db = FakeDB(exists_ids={100})
        update = self._run(db, [])
        self.assertTrue(any("Usage:" in t for t in update.message.replies))

    def test_key_not_found(self):
        db = FakeDB(exists_ids={100}, key_result=None)
        update = self._run(db, ["starter20"])
        self.assertTrue(any("does not exist" in t for t in update.message.replies))

    def test_key_exhausted(self):
        db = FakeDB(exists_ids={100}, key_result=-1)
        update = self._run(db, ["starter20"])
        self.assertTrue(any("maximum number of uses" in t for t in update.message.replies))

    def test_key_expired(self):
        db = FakeDB(exists_ids={100}, key_result=-2)
        update = self._run(db, ["starter20"])
        self.assertTrue(any("expired" in t for t in update.message.replies))

    def test_key_already_used(self):
        db = FakeDB(exists_ids={100}, key_result=-3)
        update = self._run(db, ["starter20"])
        self.assertTrue(any("already redeemed" in t for t in update.message.replies))

    def test_key_redeemed(self):
        db = FakeDB(exists_ids={100}, key_result=20, balance=25)
        update = self._run(db, ["starter20"])
        self.assertTrue(
            any("redeemed successfully" in t and "20" in t for t in update.message.replies)
        )


class HistoryCommandTests(unittest.TestCase):
    def test_empty_history(self):
        update = FakeUpdate()
        db = FakeDB(exists_ids={100})
        asyncio.run(history_command(update, FakeContext([]), db))
        self.assertTrue(any("No verifications yet" in t for t in update.message.replies))

    def test_history_lists_records(self):
        update = FakeUpdate()
        db = FakeDB(exists_ids={100})
        db.verifications = [
            {
                "created_at": "2026-01-01 10:00:00",
                "verification_type": "spotify_student",
                "status": "success",
                "verification_id": "abc123",
            }
        ]
        asyncio.run(history_command(update, FakeContext([]), db))
        text = update.message.replies[0]
        self.assertIn("spotify_student", text)
        self.assertIn("abc123", text)

    def test_unregistered_user_is_asked_to_register(self):
        update = FakeUpdate()
        db = FakeDB()
        asyncio.run(history_command(update, FakeContext([]), db))
        self.assertTrue(any("/start" in t for t in update.message.replies))


if __name__ == "__main__":
    unittest.main()
