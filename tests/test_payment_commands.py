"""Tests for the payment command handlers (fakes, no Telegram/network)."""
import asyncio
import json
import os
import unittest
from unittest.mock import patch

import config
from handlers.payment_commands import (
    buy_command,
    cancelorder_command,
    confirmorder_command,
    orders_command,
    paystats_command,
    precheckout_callback,
    refundorder_command,
    resetpackages_command,
    setpackages_command,
    successful_payment_handler,
)
from utils import payments


class FakeMessage:
    def __init__(self):
        self.replies = []
        self.invoices = []
        self.successful_payment = None

    async def reply_text(self, text, parse_mode=None):
        self.replies.append(text)
        return self

    async def reply_invoice(self, **kwargs):
        self.invoices.append(kwargs)
        return self


class FakeInvoiceMessage(FakeMessage):
    """Message whose reply_invoice raises (provider error)."""

    async def reply_invoice(self, **kwargs):
        self.invoices.append(kwargs)
        raise RuntimeError("invoice failed")


class FakeUser:
    def __init__(self, user_id=100, username="tester", full_name="Test Er"):
        self.id = user_id
        self.username = username
        self.full_name = full_name


class FakeUpdate:
    def __init__(self, user_id=100, message=None):
        self.effective_user = FakeUser(user_id)
        self.effective_chat = None  # private chat
        self.message = message or FakeMessage()
        self.pre_checkout_query = None


class FakeBot:
    def __init__(self):
        self.sent = []

    async def send_message(self, chat_id=None, text=None, parse_mode=None):
        self.sent.append((chat_id, text))


class FakeContext:
    def __init__(self, args=None, bot=None):
        self.args = list(args or [])
        self.bot = bot or FakeBot()


class FakePreCheckoutQuery:
    def __init__(self, user_id=100, payload="PAY-ABC", currency="USD", total_amount=100):
        self.from_user = FakeUser(user_id)
        self.invoice_payload = payload
        self.currency = currency
        self.total_amount = total_amount
        self.answers = []

    async def answer(self, ok=True, error_message=None):
        self.answers.append((ok, error_message))


class FakeSuccessfulPayment:
    def __init__(self, payload="PAY-ABC", charge_id="CHG-1"):
        self.invoice_payload = payload
        self.telegram_payment_charge_id = charge_id
        self.currency = "USD"
        self.total_amount = 100


class FakeDB:
    def __init__(self, exists_ids=(100,), blocked=()):
        self.exists_ids = set(exists_ids)
        self.blocked = set(blocked)
        self.orders = {}
        self.created = []
        self.cancel_calls = []
        self.create_result = "PAY-NEW123456"
        self.mark_result = payments.RESULT_GRANTED
        self.cancel_result = payments.RESULT_GRANTED
        self.refund_result = payments.RESULT_GRANTED
        self.stats = {
            payments.STATUS_PENDING: {"count": 1, "amount": 100, "credits": 5},
            payments.STATUS_PAID: {"count": 2, "amount": 350, "credits": 25},
        }
        self.settings = {}
        self.settings_written = []

    def user_exists(self, user_id):
        return user_id in self.exists_ids

    def is_user_blocked(self, user_id):
        return user_id in self.blocked

    def get_user(self, user_id):
        return {"user_id": user_id, "balance": 7}

    def create_payment_order(
        self, user_id, package_id, credits, amount, currency, provider, order_id=None
    ):
        self.created.append(
            (user_id, package_id, credits, amount, currency, provider, order_id)
        )
        return self.create_result

    def get_payment_order(self, order_id):
        return self.orders.get(order_id)

    def get_user_payment_orders(self, user_id, limit=10):
        return [o for o in self.orders.values() if o.get("user_id") == user_id]

    def mark_payment_order_paid(self, order_id, provider_ref=""):
        return self.mark_result

    def cancel_payment_order(self, order_id):
        self.cancel_calls.append(order_id)
        return self.cancel_result

    def refund_payment_order(self, order_id):
        return self.refund_result

    def get_payment_stats(self):
        return dict(self.stats)

    def get_setting(self, key):
        return self.settings.get(key)

    def set_setting(self, key, value):
        self.settings[key] = value
        self.settings_written.append((key, value))
        return True

    def delete_setting(self, key):
        self.settings.pop(key, None)
        self.settings_written.append((key, None))
        return True


MANUAL_ENV = {
    "PAYMENT_PROVIDER": "manual",
    "PAYMENT_CURRENCY": "USD",
    "PAYMENT_INSTRUCTIONS": "Send the amount to IBAN XX00 1234 and mention the order id.",
}


class BuyCommandTests(unittest.TestCase):
    def run_buy(self, update, context, db, env=None):
        env = dict(MANUAL_ENV, **(env or {}))
        with patch.dict(os.environ, env, clear=True):
            asyncio.run(buy_command(update, context, db))

    def test_lists_packages_without_argument(self):
        update = FakeUpdate()
        self.run_buy(update, FakeContext([]), FakeDB())
        text = update.message.replies[0]
        self.assertIn("/buy starter", text)
        self.assertIn("USD 1.00", text)

    def test_unknown_package_shows_error_and_list(self):
        update = FakeUpdate()
        self.run_buy(update, FakeContext(["nope"]), FakeDB())
        text = update.message.replies[0]
        self.assertIn("Unknown package", text)
        self.assertIn("/buy starter", text)

    def test_buy_creates_pending_order_with_instructions(self):
        db = FakeDB()
        update = FakeUpdate()
        self.run_buy(update, FakeContext(["starter"]), db)

        self.assertEqual(
            db.created,
            [(100, "starter", 5, 100, "USD", "manual", None)],
        )
        text = update.message.replies[0]
        self.assertIn("PAY-NEW123456", text)
        self.assertIn("USD 1.00", text)
        self.assertIn("IBAN XX00 1234", text)
        self.assertIn("/orders", text)

    def test_registration_is_required(self):
        update = FakeUpdate()
        self.run_buy(update, FakeContext(["starter"]), FakeDB(exists_ids=()))
        self.assertIn("register first", update.message.replies[0].lower())

    def test_blocked_user_is_rejected(self):
        update = FakeUpdate()
        self.run_buy(update, FakeContext(["starter"]), FakeDB(blocked={100}))
        self.assertIn("blocked", update.message.replies[0])

    def test_disabled_provider_stops_the_flow(self):
        db = FakeDB()
        update = FakeUpdate()
        self.run_buy(update, FakeContext(["starter"]), db, env={"PAYMENT_PROVIDER": "disabled"})
        self.assertIn("disabled", update.message.replies[0])
        self.assertEqual(db.created, [])

    def test_telegram_provider_sends_invoice(self):
        db = FakeDB()
        update = FakeUpdate()
        self.run_buy(
            update,
            FakeContext(["starter"]),
            db,
            env={"PAYMENT_PROVIDER": "telegram", "TELEGRAM_PAYMENT_TOKEN": "tok-123"},
        )
        self.assertEqual(len(update.message.invoices), 1)
        invoice = update.message.invoices[0]
        self.assertEqual(invoice["payload"], "PAY-NEW123456")
        self.assertEqual(invoice["provider_token"], "tok-123")
        self.assertEqual(invoice["currency"], "USD")
        self.assertEqual(invoice["prices"][0].amount, 100)

    def test_failed_invoice_cancels_the_order(self):
        db = FakeDB()
        update = FakeUpdate(message=FakeInvoiceMessage())
        self.run_buy(
            update,
            FakeContext(["starter"]),
            db,
            env={"PAYMENT_PROVIDER": "telegram", "TELEGRAM_PAYMENT_TOKEN": "tok-123"},
        )
        self.assertEqual(db.cancel_calls, ["PAY-NEW123456"])
        self.assertIn("cancelled", update.message.replies[0])

    def test_order_creation_failure_is_reported(self):
        db = FakeDB()
        db.create_result = None
        update = FakeUpdate()
        self.run_buy(update, FakeContext(["starter"]), db)
        self.assertIn("Could not create", update.message.replies[0])


class OrdersCommandTests(unittest.TestCase):
    def test_empty_history(self):
        update = FakeUpdate()
        with patch.dict(os.environ, MANUAL_ENV, clear=True):
            asyncio.run(orders_command(update, FakeContext([]), FakeDB()))
        self.assertIn("No payment orders", update.message.replies[0])

    def test_orders_are_listed_with_status(self):
        db = FakeDB()
        db.orders["PAY-ABC"] = {
            "order_id": "PAY-ABC",
            "user_id": 100,
            "package_id": "starter",
            "credits": 5,
            "amount": 100,
            "currency": "USD",
            "status": payments.STATUS_PENDING,
        }
        update = FakeUpdate()
        with patch.dict(os.environ, MANUAL_ENV, clear=True):
            asyncio.run(orders_command(update, FakeContext([]), db))
        text = update.message.replies[0]
        self.assertIn("PAY-ABC", text)
        self.assertIn("pending", text)


class PreCheckoutTests(unittest.TestCase):
    def make_update(self, query):
        update = FakeUpdate()
        update.pre_checkout_query = query
        return update

    def run_precheckout(self, update, db):
        asyncio.run(precheckout_callback(update, FakeContext([]), db))

    def make_db_with_order(self, **overrides):
        db = FakeDB()
        order = {
            "order_id": "PAY-ABC",
            "user_id": 100,
            "credits": 5,
            "amount": 100,
            "currency": "USD",
            "provider": payments.PROVIDER_TELEGRAM,
            "status": payments.STATUS_PENDING,
        }
        order.update(overrides)
        db.orders["PAY-ABC"] = order
        return db

    def test_matching_order_is_accepted(self):
        query = FakePreCheckoutQuery()
        self.run_precheckout(self.make_update(query), self.make_db_with_order())
        self.assertEqual(query.answers, [(True, None)])

    def test_unknown_order_is_refused(self):
        query = FakePreCheckoutQuery(payload="PAY-XXX")
        self.run_precheckout(self.make_update(query), FakeDB())
        self.assertFalse(query.answers[0][0])

    def test_other_users_order_is_refused(self):
        query = FakePreCheckoutQuery(user_id=999)
        self.run_precheckout(self.make_update(query), self.make_db_with_order())
        self.assertFalse(query.answers[0][0])

    def test_amount_mismatch_is_refused(self):
        query = FakePreCheckoutQuery(total_amount=999)
        self.run_precheckout(self.make_update(query), self.make_db_with_order())
        self.assertFalse(query.answers[0][0])

    def test_settled_order_is_refused(self):
        query = FakePreCheckoutQuery()
        self.run_precheckout(
            self.make_update(query),
            self.make_db_with_order(status=payments.STATUS_PAID),
        )
        self.assertFalse(query.answers[0][0])


class SuccessfulPaymentTests(unittest.TestCase):
    def run_payment(self, update, db):
        asyncio.run(successful_payment_handler(update, FakeContext([]), db))

    def make_update(self):
        update = FakeUpdate()
        update.message.successful_payment = FakeSuccessfulPayment()
        return update

    def test_payment_grants_credits(self):
        db = FakeDB()
        db.orders["PAY-ABC"] = {
            "order_id": "PAY-ABC",
            "user_id": 100,
            "credits": 5,
            "amount": 100,
            "currency": "USD",
            "provider": payments.PROVIDER_TELEGRAM,
            "status": payments.STATUS_PENDING,
        }
        update = self.make_update()
        self.run_payment(update, db)
        text = update.message.replies[0]
        self.assertIn("Payment received", text)
        self.assertIn("5", text)
        self.assertIn("7", text)  # current balance

    def test_duplicate_notification_is_idempotent(self):
        db = FakeDB()
        db.mark_result = payments.RESULT_ALREADY_PAID
        update = self.make_update()
        self.run_payment(update, db)
        self.assertIn("already paid", update.message.replies[0])

    def test_recording_failure_asks_for_the_order_id(self):
        db = FakeDB()
        db.mark_result = payments.RESULT_ERROR
        update = self.make_update()
        self.run_payment(update, db)
        self.assertIn("PAY-ABC", update.message.replies[0])
        self.assertIn("administrator", update.message.replies[0])


class AdminOrderCommandTests(unittest.TestCase):
    def make_order(self, status=payments.STATUS_PENDING):
        return {
            "order_id": "PAY-ABC",
            "user_id": 100,
            "package_id": "starter",
            "credits": 5,
            "amount": 100,
            "currency": "USD",
            "status": status,
        }

    def test_non_admin_cannot_confirm(self):
        update = FakeUpdate(config.ADMIN_USER_ID + 1)
        asyncio.run(confirmorder_command(update, FakeContext(["PAY-ABC"]), FakeDB()))
        self.assertIn("not authorized", update.message.replies[0].lower())

    def test_confirmorder_grants_and_notifies_the_buyer(self):
        db = FakeDB()
        db.orders["PAY-ABC"] = self.make_order()
        context = FakeContext(["PAY-ABC", "TX1"])
        update = FakeUpdate(config.ADMIN_USER_ID)
        asyncio.run(confirmorder_command(update, context, db))
        self.assertIn("confirmed", update.message.replies[0])
        self.assertEqual(context.bot.sent[0][0], 100)

    def test_confirmorder_reports_already_paid(self):
        db = FakeDB()
        db.orders["PAY-ABC"] = self.make_order()
        db.mark_result = payments.RESULT_ALREADY_PAID
        update = FakeUpdate(config.ADMIN_USER_ID)
        asyncio.run(confirmorder_command(update, FakeContext(["PAY-ABC"]), db))
        self.assertIn("no credits were added twice", update.message.replies[0])

    def test_confirmorder_reports_unknown_order(self):
        update = FakeUpdate(config.ADMIN_USER_ID)
        asyncio.run(confirmorder_command(update, FakeContext(["PAY-XXX"]), FakeDB()))
        self.assertIn("does not exist", update.message.replies[0])

    def test_confirmorder_requires_arguments(self):
        update = FakeUpdate(config.ADMIN_USER_ID)
        asyncio.run(confirmorder_command(update, FakeContext([]), FakeDB()))
        self.assertIn("Usage:", update.message.replies[0])

    def test_cancelorder_cancels_pending_order(self):
        db = FakeDB()
        db.orders["PAY-ABC"] = self.make_order()
        update = FakeUpdate(config.ADMIN_USER_ID)
        asyncio.run(cancelorder_command(update, FakeContext(["PAY-ABC"]), db))
        self.assertIn("cancelled", update.message.replies[0])

    def test_cancelorder_reports_settled_order(self):
        db = FakeDB()
        db.orders["PAY-ABC"] = self.make_order()
        db.cancel_result = payments.RESULT_NOT_PENDING
        update = FakeUpdate(config.ADMIN_USER_ID)
        asyncio.run(cancelorder_command(update, FakeContext(["PAY-ABC"]), db))
        self.assertIn("no longer pending", update.message.replies[0])

    def test_refundorder_reports_insufficient_credits(self):
        db = FakeDB()
        db.orders["PAY-ABC"] = self.make_order(status=payments.STATUS_PAID)
        db.refund_result = payments.RESULT_INSUFFICIENT
        update = FakeUpdate(config.ADMIN_USER_ID)
        asyncio.run(refundorder_command(update, FakeContext(["PAY-ABC"]), db))
        self.assertIn("manually", update.message.replies[0])

    def test_refundorder_refunds_and_notifies(self):
        db = FakeDB()
        db.orders["PAY-ABC"] = self.make_order(status=payments.STATUS_PAID)
        context = FakeContext(["PAY-ABC"])
        update = FakeUpdate(config.ADMIN_USER_ID)
        asyncio.run(refundorder_command(update, context, db))
        self.assertIn("refunded", update.message.replies[0])
        self.assertEqual(context.bot.sent[0][0], 100)

    def test_paystats_shows_provider_and_orders(self):
        update = FakeUpdate(config.ADMIN_USER_ID)
        with patch.dict(os.environ, MANUAL_ENV, clear=True):
            asyncio.run(paystats_command(update, FakeContext([]), FakeDB()))
        text = update.message.replies[0]
        self.assertIn("manual", text)
        self.assertIn("pending", text)
        self.assertIn("paid", text)
        self.assertIn("USD 1.00", text)

    def test_paystats_never_shows_the_provider_token(self):
        env = dict(
            MANUAL_ENV,
            PAYMENT_PROVIDER="telegram",
            TELEGRAM_PAYMENT_TOKEN="super-secret-token",
        )
        update = FakeUpdate(config.ADMIN_USER_ID)
        with patch.dict(os.environ, env, clear=True):
            asyncio.run(paystats_command(update, FakeContext([]), FakeDB()))
        self.assertNotIn("super-secret-token", update.message.replies[0])

    def test_setpackages_rejects_invalid_json(self):
        update = FakeUpdate(config.ADMIN_USER_ID)
        asyncio.run(setpackages_command(update, FakeContext(["not-json"]), FakeDB()))
        self.assertIn("Invalid package list", update.message.replies[0])

    def test_setpackages_stores_the_override(self):
        db = FakeDB()
        update = FakeUpdate(config.ADMIN_USER_ID)
        raw = '[{"id": "a", "credits": 3, "price": 900}]'
        asyncio.run(setpackages_command(update, FakeContext([raw]), db))
        self.assertIn("Packages updated", update.message.replies[0])
        self.assertEqual(db.settings_written[0][0], payments.PACKAGES_SETTING_KEY)
        self.assertEqual(json.loads(db.settings_written[0][1])[0]["id"], "a")

    def test_resetpackages_removes_the_override(self):
        db = FakeDB()
        update = FakeUpdate(config.ADMIN_USER_ID)
        with patch.dict(os.environ, MANUAL_ENV, clear=True):
            asyncio.run(resetpackages_command(update, FakeContext([]), db))
        self.assertIn("override removed", update.message.replies[0])
        self.assertEqual(db.settings_written[0], (payments.PACKAGES_SETTING_KEY, None))


if __name__ == "__main__":
    unittest.main()
