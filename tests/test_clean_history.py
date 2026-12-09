"""Tests for /cleanhistory and for the closed Bolt.new platform."""
import asyncio
import unittest

import config
from handlers.admin_commands import cleanhistory_command
from utils import platforms


class FakeMessage:
    def __init__(self):
        self.replies = []

    async def reply_text(self, text, parse_mode=None):
        self.replies.append(text)
        return self


class FakeUser:
    def __init__(self, user_id):
        self.id = user_id


class FakeUpdate:
    def __init__(self, user_id):
        self.effective_user = FakeUser(user_id)
        self.effective_chat = None
        self.message = FakeMessage()


class FakeContext:
    def __init__(self, args):
        self.args = args


class FakeDB:
    def __init__(self, deleted=3, fail=False):
        self.deleted = deleted
        self.fail = fail
        self.calls = []

    def delete_old_verifications(self, days):
        self.calls.append(days)
        return None if self.fail else self.deleted


class CleanHistoryTests(unittest.TestCase):
    def run_command(self, args, db, user_id=None):
        update = FakeUpdate(config.ADMIN_USER_ID if user_id is None else user_id)
        asyncio.run(cleanhistory_command(update, FakeContext(args), db))
        return update.message.replies

    def test_default_keeps_thirty_days(self):
        db = FakeDB(deleted=4)
        replies = self.run_command([], db)

        self.assertEqual(db.calls, [30])
        self.assertIn("4", replies[0])

    def test_all_deletes_every_record(self):
        db = FakeDB(deleted=12)
        self.run_command(["all"], db)

        self.assertEqual(db.calls, [0])

    def test_bad_value_shows_the_usage(self):
        db = FakeDB()
        replies = self.run_command(["soon"], db)

        self.assertEqual(db.calls, [])
        self.assertIn("Usage", replies[0])

    def test_non_admin_is_refused(self):
        db = FakeDB()
        replies = self.run_command([], db, user_id=config.ADMIN_USER_ID + 1)

        self.assertEqual(db.calls, [])
        self.assertIn("not authorized", replies[0])

    def test_failure_is_reported(self):
        db = FakeDB(fail=True)
        replies = self.run_command([], db)

        self.assertIn("Failed", replies[0])


class ClosedPlatformTests(unittest.TestCase):
    def test_bolt_is_closed(self):
        platform = platforms.get_platform("bolt")

        self.assertTrue(platform.disabled)
        self.assertTrue(platform.closed_note)

    def test_the_other_platforms_stay_open(self):
        for key in ("one", "k12", "spotify", "youtube", "military"):
            self.assertFalse(platforms.get_platform(key).disabled, key)


if __name__ == "__main__":
    unittest.main()
