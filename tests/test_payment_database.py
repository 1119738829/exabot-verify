"""Tests for the payment order database logic (no real MySQL required)."""
import datetime
import re
import unittest
from contextlib import contextmanager

import pymysql

from database_mysql import MySQLDatabase
from utils.payments import (
    RESULT_ALREADY_PAID,
    RESULT_ERROR,
    RESULT_GRANTED,
    RESULT_INSUFFICIENT,
    RESULT_NOT_FOUND,
    RESULT_NOT_PENDING,
    STATUS_CANCELLED,
    STATUS_PAID,
    STATUS_PENDING,
    STATUS_REFUNDED,
)


class ScriptedCursor:
    """Cursor stub returning scripted rowcounts/results for executed statements."""

    def __init__(self, order=None, rowcounts=None, rows=None, raises=None):
        self.order = order
        self.rowcounts = list(rowcounts or [])
        self.rows = list(rows or [])
        self.raises = raises
        self.executed = []
        self.rowcount = 0
        self._select_pending = False

    def execute(self, sql, params=None):
        sql = " ".join(sql.split())
        self.executed.append((sql, params))
        if self.raises:
            raise self.raises
        if sql.startswith("SELECT"):
            self._select_pending = True
            self.rowcount = 1 if self.order else 0
        else:
            self._select_pending = False
            self.rowcount = self.rowcounts.pop(0) if self.rowcounts else 1

    def fetchone(self):
        if self._select_pending and self.order:
            self._select_pending = False
            return self.order
        return None

    def fetchall(self):
        return list(self.rows)

    def close(self):
        pass

    def updates(self):
        return [entry for entry in self.executed if entry[0].startswith("UPDATE")]


def make_db(cursor, user_exists=True):
    """Build a MySQLDatabase without connecting to any server."""
    db = MySQLDatabase.__new__(MySQLDatabase)
    db.user_exists = lambda user_id: user_exists  # type: ignore[method-assign]

    @contextmanager
    def _managed_cursor(dict_cursor=False):
        yield cursor

    @contextmanager
    def _transaction_cursor(dict_cursor=False):
        yield cursor

    db._managed_cursor = _managed_cursor  # type: ignore[method-assign]
    db._transaction_cursor = _transaction_cursor  # type: ignore[method-assign]
    return db


PENDING_ORDER = {
    "order_id": "PAY-ABC",
    "user_id": 100,
    "package_id": "starter",
    "credits": 5,
    "amount": 100,
    "currency": "USD",
    "provider": "manual",
    "status": STATUS_PENDING,
}


def order_with_status(status):
    return dict(PENDING_ORDER, status=status)


class MarkPaymentOrderPaidTests(unittest.TestCase):
    def test_pending_order_grants_credits_once(self):
        cursor = ScriptedCursor(order=dict(PENDING_ORDER))
        db = make_db(cursor)
        self.assertEqual(db.mark_payment_order_paid("PAY-ABC", "TX1"), RESULT_GRANTED)

        updates = cursor.updates()
        self.assertEqual(len(updates), 2)
        # pending -> paid with the provider reference
        self.assertIn("UPDATE payment_orders", updates[0][0])
        self.assertEqual(updates[0][1], (STATUS_PAID, "TX1", "PAY-ABC", STATUS_PENDING))
        # credits granted to the buyer
        self.assertIn("UPDATE users SET balance = balance + %s", updates[1][0])
        self.assertEqual(updates[1][1], (5, 100))

    def test_select_uses_row_locking(self):
        cursor = ScriptedCursor(order=dict(PENDING_ORDER))
        make_db(cursor).mark_payment_order_paid("PAY-ABC")
        self.assertIn("FOR UPDATE", cursor.executed[0][0])

    def test_already_paid_grants_nothing_twice(self):
        """Regression: a retried provider callback must not double-credit."""
        cursor = ScriptedCursor(order=order_with_status(STATUS_PAID))
        db = make_db(cursor)
        self.assertEqual(db.mark_payment_order_paid("PAY-ABC"), RESULT_ALREADY_PAID)
        self.assertEqual(cursor.updates(), [])

    def test_cancelled_order_is_refused(self):
        cursor = ScriptedCursor(order=order_with_status(STATUS_CANCELLED))
        db = make_db(cursor)
        self.assertEqual(db.mark_payment_order_paid("PAY-ABC"), RESULT_NOT_PENDING)
        self.assertEqual(cursor.updates(), [])

    def test_unknown_order_is_reported(self):
        cursor = ScriptedCursor(order=None)
        db = make_db(cursor)
        self.assertEqual(db.mark_payment_order_paid("PAY-XXX"), RESULT_NOT_FOUND)
        self.assertEqual(cursor.updates(), [])

    def test_empty_order_id_is_rejected_without_query(self):
        cursor = ScriptedCursor(order=dict(PENDING_ORDER))
        db = make_db(cursor)
        self.assertEqual(db.mark_payment_order_paid(""), RESULT_NOT_FOUND)
        self.assertEqual(cursor.executed, [])

    def test_lost_race_grants_nothing(self):
        """If another worker settles the order first the balance stays untouched."""
        cursor = ScriptedCursor(order=dict(PENDING_ORDER), rowcounts=[0])
        db = make_db(cursor)
        self.assertEqual(db.mark_payment_order_paid("PAY-ABC"), RESULT_NOT_PENDING)
        updates = cursor.updates()
        self.assertEqual(len(updates), 1)  # only the failed order UPDATE

    def test_database_error_is_reported(self):
        cursor = ScriptedCursor(raises=RuntimeError("boom"))
        db = make_db(cursor)
        self.assertEqual(db.mark_payment_order_paid("PAY-ABC"), RESULT_ERROR)


class CancelPaymentOrderTests(unittest.TestCase):
    def test_pending_order_is_cancelled(self):
        cursor = ScriptedCursor(order=dict(PENDING_ORDER))
        db = make_db(cursor)
        self.assertEqual(db.cancel_payment_order("PAY-ABC"), RESULT_GRANTED)
        self.assertEqual(cursor.updates()[0][1], (STATUS_CANCELLED, "PAY-ABC", STATUS_PENDING))

    def test_paid_order_cannot_be_cancelled(self):
        cursor = ScriptedCursor(order=order_with_status(STATUS_PAID))
        db = make_db(cursor)
        self.assertEqual(db.cancel_payment_order("PAY-ABC"), RESULT_NOT_PENDING)
        self.assertEqual(cursor.updates(), [])

    def test_unknown_order_is_reported(self):
        cursor = ScriptedCursor(order=None)
        self.assertEqual(make_db(cursor).cancel_payment_order("PAY-XXX"), RESULT_NOT_FOUND)


class RefundPaymentOrderTests(unittest.TestCase):
    def test_refund_claws_credits_back(self):
        cursor = ScriptedCursor(order=order_with_status(STATUS_PAID))
        db = make_db(cursor)
        self.assertEqual(db.refund_payment_order("PAY-ABC"), RESULT_GRANTED)

        updates = cursor.updates()
        self.assertEqual(len(updates), 2)
        self.assertIn("UPDATE users SET balance = balance - %s", updates[0][0])
        self.assertEqual(updates[0][1], (5, 100, 5))
        self.assertEqual(updates[1][1], (STATUS_REFUNDED, "PAY-ABC", STATUS_PAID))

    def test_refund_is_refused_when_credits_were_spent(self):
        """A refund must never push a balance below zero."""
        cursor = ScriptedCursor(order=order_with_status(STATUS_PAID), rowcounts=[0])
        db = make_db(cursor)
        self.assertEqual(db.refund_payment_order("PAY-ABC"), RESULT_INSUFFICIENT)
        self.assertEqual(len(cursor.updates()), 1)  # order stays paid

    def test_pending_order_cannot_be_refunded(self):
        cursor = ScriptedCursor(order=dict(PENDING_ORDER))
        db = make_db(cursor)
        self.assertEqual(db.refund_payment_order("PAY-ABC"), RESULT_NOT_PENDING)
        self.assertEqual(cursor.updates(), [])

    def test_unknown_order_is_reported(self):
        cursor = ScriptedCursor(order=None)
        self.assertEqual(make_db(cursor).refund_payment_order("PAY-XXX"), RESULT_NOT_FOUND)


class CreatePaymentOrderTests(unittest.TestCase):
    def test_valid_order_is_inserted_as_pending(self):
        cursor = ScriptedCursor()
        db = make_db(cursor)
        order_id = db.create_payment_order(
            100, "starter", 5, 100, "USD", "manual", order_id="PAY-FIXED"
        )
        self.assertEqual(order_id, "PAY-FIXED")
        sql, params = cursor.executed[0]
        self.assertIn("INSERT INTO payment_orders", sql)
        self.assertEqual(
            params,
            ("PAY-FIXED", 100, "starter", 5, 100, "USD", "manual", STATUS_PENDING),
        )

    def test_order_id_is_generated_when_missing(self):
        cursor = ScriptedCursor()
        db = make_db(cursor)
        order_id = db.create_payment_order(100, "starter", 5, 100, "USD", "manual")
        self.assertRegex(order_id, re.compile(r"^PAY-[0-9A-F]{10}$"))

    def test_invalid_amount_or_credits_is_rejected(self):
        cursor = ScriptedCursor()
        db = make_db(cursor)
        self.assertIsNone(db.create_payment_order(100, "starter", 0, 100, "USD", "manual"))
        self.assertIsNone(db.create_payment_order(100, "starter", 5, 0, "USD", "manual"))
        self.assertIsNone(db.create_payment_order(100, "", 5, 100, "USD", "manual"))
        self.assertEqual(cursor.executed, [])

    def test_unknown_user_is_rejected(self):
        cursor = ScriptedCursor()
        db = make_db(cursor, user_exists=False)
        self.assertIsNone(db.create_payment_order(100, "starter", 5, 100, "USD", "manual"))
        self.assertEqual(cursor.executed, [])

    def test_duplicate_order_id_is_rejected(self):
        cursor = ScriptedCursor(raises=pymysql.err.IntegrityError(1062, "Duplicate entry"))
        db = make_db(cursor)
        self.assertIsNone(
            db.create_payment_order(100, "starter", 5, 100, "USD", "manual", order_id="PAY-X")
        )

    def test_database_error_is_reported(self):
        cursor = ScriptedCursor(raises=RuntimeError("boom"))
        db = make_db(cursor)
        self.assertIsNone(db.create_payment_order(100, "starter", 5, 100, "USD", "manual"))


class PaymentOrderReadTests(unittest.TestCase):
    def test_get_payment_order_formats_timestamps(self):
        row = dict(
            PENDING_ORDER,
            created_at=datetime.datetime(2026, 1, 2, 3, 4, 5),
            paid_at=None,
        )
        cursor = ScriptedCursor(order=row)
        order = make_db(cursor).get_payment_order("PAY-ABC")
        self.assertEqual(order["created_at"], "2026-01-02T03:04:05")
        self.assertIsNone(order["paid_at"])

    def test_get_payment_order_returns_none_when_missing(self):
        cursor = ScriptedCursor(order=None)
        self.assertIsNone(make_db(cursor).get_payment_order("PAY-XXX"))

    def test_empty_order_id_is_rejected_without_query(self):
        cursor = ScriptedCursor(order=dict(PENDING_ORDER))
        self.assertIsNone(make_db(cursor).get_payment_order(""))
        self.assertEqual(cursor.executed, [])

    def test_get_user_payment_orders_is_limited(self):
        cursor = ScriptedCursor(rows=[dict(PENDING_ORDER)])
        orders = make_db(cursor).get_user_payment_orders(100, limit=5)
        self.assertEqual(len(orders), 1)
        sql, params = cursor.executed[0]
        self.assertIn("WHERE user_id = %s", sql)
        self.assertIn("LIMIT %s", sql)
        self.assertEqual(params, (100, 5))

    def test_get_payment_orders_filters_by_status(self):
        cursor = ScriptedCursor(rows=[dict(PENDING_ORDER)])
        orders = make_db(cursor).get_payment_orders(status=STATUS_PENDING)
        self.assertEqual(len(orders), 1)
        sql, params = cursor.executed[0]
        self.assertIn("WHERE status = %s", sql)
        self.assertEqual(params, (STATUS_PENDING, 50))

    def test_get_payment_stats_groups_by_status(self):
        cursor = ScriptedCursor(
            rows=[
                {"status": "paid", "count": 3, "amount": 750, "credits": 60},
                {"status": "pending", "count": 1, "amount": 100, "credits": 5},
            ]
        )
        stats = make_db(cursor).get_payment_stats()
        self.assertEqual(stats["paid"], {"count": 3, "amount": 750, "credits": 60})
        self.assertEqual(stats["pending"], {"count": 1, "amount": 100, "credits": 5})

    def test_get_payment_stats_survives_errors(self):
        cursor = ScriptedCursor(raises=RuntimeError("boom"))
        self.assertEqual(make_db(cursor).get_payment_stats(), {})


if __name__ == "__main__":
    unittest.main()
