"""Tests for database credit-safety logic (no real MySQL required)."""
import unittest
from contextlib import contextmanager

import config
from database_mysql import MySQLDatabase


class FakeCursor:
    """Minimal cursor stub with configurable rowcount/results."""

    def __init__(self, rowcount=0, fetchone_result=None):
        self.rowcount = rowcount
        self._fetchone = fetchone_result
        self.executed = []

    def execute(self, sql, params=None):
        self.executed.append((" ".join(sql.split()), params))

    def fetchone(self):
        return self._fetchone

    def fetchall(self):
        return []

    def close(self):
        pass


def make_db(cursor):
    """Build a MySQLDatabase without connecting to any server."""
    db = MySQLDatabase.__new__(MySQLDatabase)
    db.user_exists = lambda user_id: True  # type: ignore[method-assign]

    @contextmanager
    def _managed_cursor(dict_cursor=False):
        yield cursor

    db._managed_cursor = _managed_cursor  # type: ignore[method-assign]
    return db


class DeductBalanceTests(unittest.TestCase):
    def test_returns_true_when_rows_updated(self):
        cursor = FakeCursor(rowcount=1)
        db = make_db(cursor)
        self.assertTrue(db.deduct_balance(1, 1))

    def test_returns_false_when_insufficient_balance(self):
        """Regression: a zero-row UPDATE must not report success (free verifications)."""
        cursor = FakeCursor(rowcount=0)
        db = make_db(cursor)
        self.assertFalse(db.deduct_balance(1, 1))

    def test_rejects_non_positive_amount(self):
        cursor = FakeCursor(rowcount=1)
        db = make_db(cursor)
        self.assertFalse(db.deduct_balance(1, 0))
        self.assertFalse(db.deduct_balance(1, -5))
        self.assertEqual(cursor.executed, [])

    def test_requires_existing_user(self):
        cursor = FakeCursor(rowcount=1)
        db = make_db(cursor)
        db.user_exists = lambda user_id: False  # type: ignore[method-assign]
        self.assertFalse(db.deduct_balance(1, 1))


class CheckinTests(unittest.TestCase):
    def test_returns_true_when_checkin_applied(self):
        cursor = FakeCursor(rowcount=1)
        db = make_db(cursor)
        self.assertTrue(db.checkin(1))

    def test_returns_false_when_already_checked_in(self):
        """Regression: duplicate check-ins must not report success."""
        cursor = FakeCursor(rowcount=0)
        db = make_db(cursor)
        self.assertFalse(db.checkin(1))


class CreateUserTests(unittest.TestCase):
    def test_self_referral_is_ignored(self):
        """Regression: /start <own_id> must not award referral credits."""
        cursor = FakeCursor(rowcount=1)
        db = make_db(cursor)
        self.assertTrue(db.create_user(10, "u", "U", invited_by=10))

        inserts = [entry for entry in cursor.executed if entry[0].startswith("INSERT")]
        # Only the user INSERT, no invitations INSERT
        self.assertEqual(len(inserts), 1)
        self.assertIsNone(inserts[0][1][-1])

        updates = [entry for entry in cursor.executed if entry[0].startswith("UPDATE")]
        self.assertEqual(updates, [])

    def test_valid_referral_updates_inviter(self):
        cursor = FakeCursor(rowcount=1)
        db = make_db(cursor)
        self.assertTrue(db.create_user(10, "u", "U", invited_by=20))

        inserts = [entry for entry in cursor.executed if entry[0].startswith("INSERT")]
        self.assertEqual(len(inserts), 2)  # user + invitation
        updates = [entry for entry in cursor.executed if entry[0].startswith("UPDATE")]
        self.assertEqual(len(updates), 1)
        # (INVITE_REWARD, inviter)
        self.assertEqual(updates[0][1], (config.INVITE_REWARD, 20))


if __name__ == "__main__":
    unittest.main()
