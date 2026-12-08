"""Telegram Stars (XTR) payment tests - fully mocked, no Telegram/network.

Nothing in this module talks to Telegram: the ``Bot`` is a fake whose
``refund_star_payment`` only records calls, and the database is an in-memory
fake that mirrors the real ``pending -> paid`` semantics. Real Telegram checks
that cannot be mocked are listed in README ("Payment tests: what is mocked and
what needs real Telegram").
"""
import asyncio
import datetime
import os
import unittest
from contextlib import contextmanager
from unittest.mock import patch

import config
from database_mysql import MySQLDatabase
from handlers.payment_commands import (
    buy_command,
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

STARS_ENV = {
    "PAYMENT_PROVIDER": "stars",
    "PAYMENT_CURRENCY": "USD",
    "PAYMENT_STARS_PER_USD": "50",
}

MANUAL_ENV = {
    "PAYMENT_PROVIDER": "manual",
    "PAYMENT_CURRENCY": "USD",
    "PAYMENT_INSTRUCTIONS": "Send the money to IBAN XX00 1234.",
}


# ---------------------------------------------------------------------------
# Fakes
# ---------------------------------------------------------------------------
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


class FailingInvoiceMessage(FakeMessage):
    async def reply_invoice(self, **kwargs):
        self.invoices.append(kwargs)
        raise RuntimeError("telegram refused the invoice")


class FakeUser:
    def __init__(self, user_id=100):
        self.id = user_id
        self.username = "tester"
        self.full_name = "Test Er"


class FakeUpdate:
    def __init__(self, user_id=100, message=None, chat_type="private"):
        self.effective_user = FakeUser(user_id)
        self.effective_chat = None if chat_type == "private" else type(
            "Chat", (), {"type": chat_type}
        )()
        self.message = message or FakeMessage()
        self.pre_checkout_query = None


class FakeBot:
    """Fake bot: records refunds, can be told to fail or claim "already refunded"."""

    def __init__(self, refund_error=None):
        self.sent = []
        self.refunds = []
        self.refund_error = refund_error

    async def send_message(self, chat_id=None, text=None, **kwargs):
        self.sent.append((chat_id, text))

    async def refund_star_payment(self, user_id=None, telegram_payment_charge_id=None):
        self.refunds.append((user_id, telegram_payment_charge_id))
        if self.refund_error:
            raise self.refund_error
        return True


class NoRefundBot(FakeBot):
    """Bot object of an older python-telegram-bot (no refund_star_payment)."""

    refund_star_payment = None


class FakeContext:
    def __init__(self, args=None, bot=None):
        self.args = list(args or [])
        self.bot = bot or FakeBot()


class FakePreCheckoutQuery:
    def __init__(self, user_id=100, payload="PAY-STARS1", currency="XTR", total_amount=50):
        self.from_user = FakeUser(user_id)
        self.invoice_payload = payload
        self.currency = currency
        self.total_amount = total_amount
        self.answers = []

    async def answer(self, ok=True, error_message=None):
        self.answers.append((ok, error_message))


class FakeSuccessfulPayment:
    def __init__(self, payload="PAY-STARS1", charge_id="CHG-STARS-1", currency="XTR", amount=50):
        self.invoice_payload = payload
        self.telegram_payment_charge_id = charge_id
        self.provider_payment_charge_id = ""
        self.currency = currency
        self.total_amount = amount


class StatefulDB:
    """In-memory database that mirrors the real payment_orders semantics."""

    def __init__(self, exists_ids=(100,), blocked=()):
        self.exists_ids = set(exists_ids)
        self.blocked = set(blocked)
        self.orders = {}
        self.balances = {user_id: 1 for user_id in self.exists_ids}
        self.created = []
        self.cancelled = []
        self.settings = {}
        self.provider_refunded = []
        self.create_result = "PAY-STARS1"
        self.fail_create = False

    # -- users ----------------------------------------------------------
    def user_exists(self, user_id):
        return user_id in self.exists_ids

    def is_user_blocked(self, user_id):
        return user_id in self.blocked

    def get_user(self, user_id):
        return {"user_id": user_id, "balance": self.balances.get(user_id, 0)}

    # -- orders ---------------------------------------------------------
    def create_payment_order(
        self, user_id, package_id, credits, amount, currency, provider, order_id=None
    ):
        self.created.append(
            (user_id, package_id, credits, amount, currency, provider)
        )
        if self.fail_create:
            return None
        order_id = order_id or self.create_result
        self.orders[order_id] = {
            "order_id": order_id,
            "user_id": user_id,
            "package_id": package_id,
            "credits": credits,
            "amount": amount,
            "currency": currency,
            "provider": provider,
            "status": payments.STATUS_PENDING,
            "provider_ref": None,
            "refunded_at": None,
        }
        return order_id

    def get_payment_order(self, order_id):
        order = self.orders.get(order_id)
        return dict(order) if order else None

    def get_user_payment_orders(self, user_id, limit=10):
        return [o for o in self.orders.values() if o["user_id"] == user_id][:limit]

    def mark_payment_order_paid(self, order_id, provider_ref=""):
        order = self.orders.get(order_id)
        if not order:
            return payments.RESULT_NOT_FOUND
        if order["status"] == payments.STATUS_PAID:
            return payments.RESULT_ALREADY_PAID
        if order["status"] != payments.STATUS_PENDING:
            return payments.RESULT_NOT_PENDING
        order["status"] = payments.STATUS_PAID
        order["provider_ref"] = provider_ref
        order["paid_at"] = datetime.datetime(2026, 1, 1, 12, 0, 0)
        self.balances[order["user_id"]] = (
            self.balances.get(order["user_id"], 0) + order["credits"]
        )
        return payments.RESULT_GRANTED

    def cancel_payment_order(self, order_id):
        order = self.orders.get(order_id)
        if not order:
            return payments.RESULT_NOT_FOUND
        if order["status"] != payments.STATUS_PENDING:
            return payments.RESULT_NOT_PENDING
        order["status"] = payments.STATUS_CANCELLED
        self.cancelled.append(order_id)
        return payments.RESULT_GRANTED

    def refund_payment_order(self, order_id):
        order = self.orders.get(order_id)
        if not order:
            return payments.RESULT_NOT_FOUND
        if order["status"] != payments.STATUS_PAID:
            return payments.RESULT_NOT_PENDING
        if self.balances.get(order["user_id"], 0) < order["credits"]:
            return payments.RESULT_INSUFFICIENT
        self.balances[order["user_id"]] -= order["credits"]
        order["status"] = payments.STATUS_REFUNDED
        return payments.RESULT_GRANTED

    def mark_payment_order_provider_refunded(self, order_id):
        order = self.orders.get(order_id)
        if not order:
            return False
        order["refunded_at"] = "2026-01-02T03:04:05"
        self.provider_refunded.append(order_id)
        return True

    def get_payment_stats(self):
        stats = {}
        for order in self.orders.values():
            entry = stats.setdefault(
                order["status"], {"count": 0, "amount": 0, "credits": 0}
            )
            entry["count"] += 1
            entry["amount"] += order["amount"]
            entry["credits"] += order["credits"]
        return stats

    def get_payment_stats_by_provider(self):
        rows = []
        for order in self.orders.values():
            for row in rows:
                if (
                    row["provider"] == order["provider"]
                    and row["currency"] == order["currency"]
                    and row["status"] == order["status"]
                ):
                    row["count"] += 1
                    row["amount"] += order["amount"]
                    row["credits"] += order["credits"]
                    break
            else:
                rows.append(
                    {
                        "provider": order["provider"],
                        "currency": order["currency"],
                        "status": order["status"],
                        "count": 1,
                        "amount": order["amount"],
                        "credits": order["credits"],
                    }
                )
        return rows

    # -- settings -------------------------------------------------------
    def get_setting(self, key):
        return self.settings.get(key)

    def set_setting(self, key, value):
        self.settings[key] = value
        return True

    def delete_setting(self, key):
        self.settings.pop(key, None)
        return True


def stars_order(**overrides):
    order = {
        "order_id": "PAY-STARS1",
        "user_id": 100,
        "package_id": "starter",
        "credits": 5,
        "amount": 50,
        "currency": payments.STARS_CURRENCY,
        "provider": payments.PROVIDER_STARS,
        "status": payments.STATUS_PENDING,
        "provider_ref": None,
        "refunded_at": None,
    }
    order.update(overrides)
    return order


def db_with_order(**overrides):
    db = StatefulDB()
    order = stars_order(**overrides)
    db.orders[order["order_id"]] = order
    return db


# ---------------------------------------------------------------------------
# Provider / readiness
# ---------------------------------------------------------------------------
class StarsProviderTests(unittest.TestCase):
    def test_stars_aliases_are_normalized(self):
        for raw in ("stars", "Stars", "STARS", "xtr", "telegram_stars", "star"):
            self.assertEqual(payments.normalize_provider(raw), payments.PROVIDER_STARS)

    def test_stars_is_an_invoice_provider(self):
        self.assertIn(payments.PROVIDER_STARS, payments.INVOICE_PROVIDERS)
        self.assertNotIn(payments.PROVIDER_MANUAL, payments.INVOICE_PROVIDERS)

    def test_stars_is_ready_without_any_token(self):
        with patch.dict(os.environ, {"PAYMENT_PROVIDER": "stars"}, clear=True):
            self.assertTrue(payments.is_payment_ready())
            self.assertEqual(payments.get_provider(), payments.PROVIDER_STARS)

    def test_stars_currency_constant(self):
        self.assertEqual(payments.STARS_CURRENCY, "XTR")

    def test_status_reports_stars_configuration(self):
        with patch.dict(os.environ, STARS_ENV, clear=True):
            status = payments.describe_payment_status()
        self.assertEqual(status["provider"], "stars")
        self.assertEqual(status["charge_currency"], "XTR")
        self.assertTrue(status["ready"])
        self.assertFalse(status["token_required"])
        self.assertEqual(status["stars"]["currency"], "XTR")
        self.assertTrue(status["stars"]["enabled"])
        self.assertFalse(status["stars"]["requires_token"])

    def test_status_of_fiat_provider_keeps_token_requirement(self):
        with patch.dict(os.environ, {"PAYMENT_PROVIDER": "telegram"}, clear=True):
            status = payments.describe_payment_status()
        self.assertEqual(status["charge_currency"], "USD")
        self.assertFalse(status["ready"])
        self.assertTrue(status["token_required"])
        self.assertFalse(status["stars"]["enabled"])

    def test_is_stars_order(self):
        self.assertTrue(payments.is_stars_order(stars_order()))
        self.assertTrue(
            payments.is_stars_order({"provider": "manual", "currency": "XTR"})
        )
        self.assertFalse(payments.is_stars_order({"provider": "manual", "currency": "USD"}))
        self.assertFalse(payments.is_stars_order(None))


# ---------------------------------------------------------------------------
# Stars pricing
# ---------------------------------------------------------------------------
class StarsPricingTests(unittest.TestCase):
    def test_stars_are_derived_from_the_fiat_price(self):
        with patch.dict(os.environ, {"PAYMENT_STARS_PER_USD": "50"}, clear=True):
            self.assertEqual(payments.derive_stars_price(100), 50)
            self.assertEqual(payments.derive_stars_price(250), 125)
        with patch.dict(os.environ, {"PAYMENT_STARS_PER_USD": "100"}, clear=True):
            self.assertEqual(payments.derive_stars_price(100), 100)

    def test_derived_stars_price_is_never_zero(self):
        with patch.dict(os.environ, {"PAYMENT_STARS_PER_USD": "50"}, clear=True):
            self.assertEqual(payments.derive_stars_price(1), 1)
            self.assertEqual(payments.derive_stars_price(0), 1)
            self.assertEqual(payments.derive_stars_price("bad"), 1)

    def test_invalid_rate_falls_back_to_the_default(self):
        for raw in ("0", "-5", "abc", "", "99999999"):
            with patch.dict(os.environ, {"PAYMENT_STARS_PER_USD": raw}, clear=True):
                self.assertEqual(
                    payments.get_stars_per_usd(), payments.DEFAULT_STARS_PER_USD
                )

    def test_explicit_stars_price_wins(self):
        package = payments.normalize_packages(
            '[{"id": "a", "credits": 5, "price": 100, "stars": 75}]'
        )[0]
        self.assertEqual(package["stars"], 75)

    def test_invalid_explicit_stars_price_is_derived(self):
        for raw in ("0", "-3", "abc", "999999999"):
            package = payments.normalize_packages(
                '[{"id": "a", "credits": 5, "price": 100, "stars": "%s"}]' % raw
            )[0]
            self.assertEqual(package["stars"], 50)

    def test_default_packages_have_stars_prices(self):
        with patch.dict(os.environ, {}, clear=True):
            packages = payments.get_packages()
        self.assertEqual([p["stars"] for p in packages], [50, 125, 250])

    def test_order_amount_and_currency_per_provider(self):
        package = {"id": "a", "credits": 5, "price": 250, "stars": 125}
        with patch.dict(os.environ, {"PAYMENT_CURRENCY": "EUR"}, clear=True):
            self.assertEqual(
                payments.get_order_amount(package, "stars"), (125, "XTR")
            )
            self.assertEqual(
                payments.get_order_amount(package, "manual"), (250, "EUR")
            )

    def test_stars_amounts_are_formatted_as_whole_stars(self):
        self.assertEqual(payments.format_price(125, "XTR"), "125 ⭐")
        self.assertEqual(payments.format_price(1, "xtr"), "1 ⭐")
        self.assertEqual(payments.format_price(250, "USD"), "USD 2.50")

    def test_stars_price_text_follows_the_provider(self):
        package = {"id": "a", "credits": 5, "price": 100, "stars": 50}
        self.assertEqual(payments.get_package_price_text(package, "stars"), "50 ⭐")
        self.assertEqual(payments.get_package_price_text(package, "manual"), "USD 1.00")


# ---------------------------------------------------------------------------
# Stars invoices
# ---------------------------------------------------------------------------
class StarsInvoiceTests(unittest.TestCase):
    def build(self, package=None, order_id="PAY-STARS1", provider="stars"):
        package = package or {
            "id": "starter",
            "name": "Starter pack",
            "credits": 5,
            "price": 100,
            "stars": 50,
        }
        return payments.build_invoice_kwargs(package, order_id, provider)

    def test_stars_invoice_uses_xtr(self):
        kwargs = self.build()
        self.assertEqual(kwargs["currency"], "XTR")

    def test_stars_invoice_sends_no_provider_token(self):
        with patch.dict(
            os.environ,
            {"TELEGRAM_PAYMENT_TOKEN": "should-never-be-used"},
            clear=True,
        ):
            kwargs = self.build()
        # The documented value for Stars is an empty provider token
        self.assertEqual(kwargs.get("provider_token", ""), "")
        self.assertNotIn("should-never-be-used", repr(kwargs))

    def test_stars_invoice_amount_is_the_number_of_stars(self):
        kwargs = self.build()
        self.assertEqual(kwargs["prices"][0].amount, 50)
        self.assertIsInstance(kwargs["prices"][0].amount, int)

    def test_stars_invoice_keeps_the_order_id_in_the_payload(self):
        self.assertEqual(self.build()["payload"], "PAY-STARS1")

    def test_stars_invoice_title_and_description_are_present(self):
        kwargs = self.build()
        self.assertIn("Starter", kwargs["title"])
        self.assertIn("5 credit", kwargs["description"])

    def test_fiat_invoice_still_uses_the_provider_token(self):
        package = {
            "id": "starter",
            "name": "Starter pack",
            "credits": 5,
            "price": 100,
            "stars": 50,
        }
        with patch.dict(
            os.environ,
            {"PAYMENT_CURRENCY": "USD", "TELEGRAM_PAYMENT_TOKEN": "fiat-token"},
            clear=True,
        ):
            kwargs = payments.build_invoice_kwargs(package, "PAY-1", "telegram")
        self.assertEqual(kwargs["currency"], "USD")
        self.assertEqual(kwargs["provider_token"], "fiat-token")
        self.assertEqual(kwargs["prices"][0].amount, 100)

    def test_invoice_fields_respect_telegram_limits(self):
        package = {
            "id": "long",
            "name": "A very long package name that exceeds the Telegram limit",
            "credits": 1_000_000,
            "price": 100,
            "stars": 50,
        }
        kwargs = self.build(package=package)
        self.assertLessEqual(len(kwargs["title"]), payments.MAX_TITLE_LEN)
        self.assertLessEqual(len(kwargs["description"]), payments.MAX_DESCRIPTION_LEN)
        self.assertLessEqual(len(kwargs["prices"][0].label), payments.MAX_LABEL_LEN)
        self.assertLessEqual(len(kwargs["payload"]), payments.MAX_PAYLOAD_LEN)

    def test_stars_price_is_always_a_positive_integer(self):
        for stars in (1, 50, 333):
            package = {
                "id": "a",
                "name": "A",
                "credits": 5,
                "price": 100,
                "stars": stars,
            }
            amount = self.build(package=package)["prices"][0].amount
            self.assertIsInstance(amount, int)
            self.assertGreaterEqual(amount, 1)

    def test_build_invoice_kwargs_defaults_to_the_configured_provider(self):
        package = {
            "id": "starter",
            "name": "Starter pack",
            "credits": 5,
            "price": 100,
            "stars": 50,
        }
        with patch.dict(os.environ, {"PAYMENT_PROVIDER": "stars"}, clear=True):
            self.assertEqual(
                payments.build_invoice_kwargs(package, "PAY-1")["currency"], "XTR"
            )


# ---------------------------------------------------------------------------
# /buy with Stars
# ---------------------------------------------------------------------------
class BuyWithStarsTests(unittest.TestCase):
    def run_buy(self, update, context, db, env=None):
        env = dict(STARS_ENV, **(env or {}))
        with patch.dict(os.environ, env, clear=True):
            asyncio.run(buy_command(update, context, db))

    def test_package_list_shows_stars_prices(self):
        update = FakeUpdate()
        self.run_buy(update, FakeContext([]), StatefulDB())
        text = update.message.replies[0]
        self.assertIn("/buy starter", text)
        self.assertIn("50 ⭐", text)
        self.assertIn("Telegram Stars", text)
        self.assertNotIn("USD 1.00", text)

    def test_buy_creates_an_xtr_order_without_provider_token(self):
        db = StatefulDB()
        update = FakeUpdate()
        self.run_buy(update, FakeContext(["starter"]), db)

        self.assertEqual(db.created, [(100, "starter", 5, 50, "XTR", "stars")])
        self.assertEqual(len(update.message.invoices), 1)
        invoice = update.message.invoices[0]
        self.assertEqual(invoice["currency"], "XTR")
        self.assertEqual(invoice.get("provider_token", ""), "")
        self.assertEqual(invoice["prices"][0].amount, 50)
        self.assertEqual(invoice["payload"], "PAY-STARS1")

    def test_buy_confirms_the_order_reference(self):
        db = StatefulDB()
        update = FakeUpdate()
        self.run_buy(update, FakeContext(["starter"]), db)
        self.assertIn("PAY-STARS1", update.message.replies[0])
        self.assertIn("50 ⭐", update.message.replies[0])

    def test_explicit_stars_price_of_the_package_is_used(self):
        db = StatefulDB()
        db.settings[payments.PACKAGES_SETTING_KEY] = (
            '[{"id": "vip", "name": "VIP", "credits": 10, "price": 900, "stars": 333}]'
        )
        update = FakeUpdate()
        self.run_buy(update, FakeContext(["vip"]), db)
        self.assertEqual(db.created, [(100, "vip", 10, 333, "XTR", "stars")])
        self.assertEqual(update.message.invoices[0]["prices"][0].amount, 333)

    def test_failed_stars_invoice_cancels_the_order(self):
        db = StatefulDB()
        update = FakeUpdate(message=FailingInvoiceMessage())
        self.run_buy(update, FakeContext(["starter"]), db)
        self.assertEqual(db.cancelled, ["PAY-STARS1"])
        self.assertIn("cancelled", update.message.replies[0])

    def test_unknown_package_is_refused(self):
        db = StatefulDB()
        update = FakeUpdate()
        self.run_buy(update, FakeContext(["nope"]), db)
        self.assertIn("Unknown package", update.message.replies[0])
        self.assertEqual(db.created, [])

    def test_stars_buy_still_requires_registration(self):
        update = FakeUpdate()
        self.run_buy(update, FakeContext(["starter"]), StatefulDB(exists_ids=()))
        self.assertIn("register first", update.message.replies[0].lower())

    def test_order_creation_failure_is_reported(self):
        db = StatefulDB()
        db.fail_create = True
        update = FakeUpdate()
        self.run_buy(update, FakeContext(["starter"]), db)
        self.assertIn("Could not create", update.message.replies[0])
        self.assertEqual(update.message.invoices, [])

    def test_manual_provider_keeps_working(self):
        db = StatefulDB()
        update = FakeUpdate()
        with patch.dict(os.environ, MANUAL_ENV, clear=True):
            asyncio.run(buy_command(update, FakeContext(["starter"]), db))
        self.assertEqual(db.created, [(100, "starter", 5, 100, "USD", "manual")])
        self.assertEqual(update.message.invoices, [])
        self.assertIn("IBAN XX00 1234", update.message.replies[0])

    def test_fiat_provider_without_token_is_refused_before_the_order(self):
        db = StatefulDB()
        update = FakeUpdate()
        with patch.dict(os.environ, {"PAYMENT_PROVIDER": "telegram"}, clear=True):
            asyncio.run(buy_command(update, FakeContext(["starter"]), db))
        self.assertEqual(db.created, [])
        self.assertIn("not configured", update.message.replies[0])


# ---------------------------------------------------------------------------
# pre_checkout_query validation
# ---------------------------------------------------------------------------
class StarsPreCheckoutTests(unittest.TestCase):
    def run_precheckout(self, update, db):
        with patch.dict(os.environ, STARS_ENV, clear=True):
            asyncio.run(precheckout_callback(update, FakeContext([]), db))

    def make_update(self, query):
        update = FakeUpdate()
        update.pre_checkout_query = query
        return update

    def assert_refused(self, query):
        self.assertEqual(len(query.answers), 1)
        self.assertFalse(query.answers[0][0])
        self.assertTrue(query.answers[0][1])

    def test_matching_stars_order_is_accepted(self):
        query = FakePreCheckoutQuery()
        self.run_precheckout(self.make_update(query), db_with_order())
        self.assertEqual(query.answers, [(True, None)])

    def test_unknown_order_is_refused(self):
        query = FakePreCheckoutQuery(payload="PAY-UNKNOWN")
        self.run_precheckout(self.make_update(query), db_with_order())
        self.assert_refused(query)

    def test_empty_payload_is_refused(self):
        query = FakePreCheckoutQuery(payload="")
        self.run_precheckout(self.make_update(query), db_with_order())
        self.assert_refused(query)

    def test_other_users_order_is_refused(self):
        query = FakePreCheckoutQuery(user_id=999)
        self.run_precheckout(self.make_update(query), db_with_order())
        self.assert_refused(query)

    def test_stars_amount_mismatch_is_refused(self):
        query = FakePreCheckoutQuery(total_amount=1)
        self.run_precheckout(self.make_update(query), db_with_order())
        self.assert_refused(query)
        self.assertIn("price", query.answers[0][1])

    def test_stars_order_paid_in_fiat_is_refused(self):
        query = FakePreCheckoutQuery(currency="USD", total_amount=50)
        self.run_precheckout(self.make_update(query), db_with_order())
        self.assert_refused(query)

    def test_fiat_order_paid_in_stars_is_refused(self):
        db = db_with_order(
            provider=payments.PROVIDER_TELEGRAM, currency="USD", amount=50
        )
        query = FakePreCheckoutQuery(currency="XTR", total_amount=50)
        self.run_precheckout(self.make_update(query), db)
        self.assert_refused(query)

    def test_manual_order_is_never_payable_with_an_invoice(self):
        db = db_with_order(provider=payments.PROVIDER_MANUAL, currency="USD", amount=100)
        query = FakePreCheckoutQuery(currency="USD", total_amount=100)
        self.run_precheckout(self.make_update(query), db)
        self.assert_refused(query)

    def test_settled_order_is_refused(self):
        db = db_with_order(status=payments.STATUS_PAID)
        query = FakePreCheckoutQuery()
        self.run_precheckout(self.make_update(query), db)
        self.assert_refused(query)

    def test_refunded_order_is_refused(self):
        db = db_with_order(status=payments.STATUS_REFUNDED)
        query = FakePreCheckoutQuery()
        self.run_precheckout(self.make_update(query), db)
        self.assert_refused(query)

    def test_update_without_query_is_ignored(self):
        update = FakeUpdate()  # pre_checkout_query is None
        self.run_precheckout(update, db_with_order())
        self.assertEqual(update.message.replies, [])


# ---------------------------------------------------------------------------
# successful_payment
# ---------------------------------------------------------------------------
class StarsSettlementTests(unittest.TestCase):
    def run_payment(self, update, db, context=None):
        with patch.dict(os.environ, STARS_ENV, clear=True):
            asyncio.run(successful_payment_handler(update, context or FakeContext([]), db))

    def make_update(self, payment=None, user_id=100):
        update = FakeUpdate(user_id)
        update.message.successful_payment = payment or FakeSuccessfulPayment()
        return update

    def test_stars_payment_grants_credits_once(self):
        db = db_with_order()
        update = self.make_update()
        self.run_payment(update, db)

        self.assertEqual(db.balances[100], 6)  # 1 starting + 5 credits
        self.assertEqual(db.orders["PAY-STARS1"]["status"], payments.STATUS_PAID)
        self.assertEqual(db.orders["PAY-STARS1"]["provider_ref"], "CHG-STARS-1")
        text = update.message.replies[0]
        self.assertIn("Stars", text)
        self.assertIn("5", text)

    def test_duplicate_successful_payment_grants_nothing_twice(self):
        """Telegram may deliver the same update twice - credits must not double."""
        db = db_with_order()
        first = self.make_update()
        self.run_payment(first, db)
        self.assertEqual(db.balances[100], 6)

        second = self.make_update()
        self.run_payment(second, db)
        self.assertEqual(db.balances[100], 6)
        self.assertIn("already paid", second.message.replies[0])

    def test_amount_mismatch_is_not_settled(self):
        db = db_with_order()
        update = self.make_update(FakeSuccessfulPayment(amount=1))
        self.run_payment(update, db)

        self.assertEqual(db.orders["PAY-STARS1"]["status"], payments.STATUS_PENDING)
        self.assertEqual(db.balances[100], 1)
        self.assertIn("does not match", update.message.replies[0])

    def test_currency_mismatch_is_not_settled(self):
        db = db_with_order()
        update = self.make_update(FakeSuccessfulPayment(currency="USD"))
        self.run_payment(update, db)

        self.assertEqual(db.orders["PAY-STARS1"]["status"], payments.STATUS_PENDING)
        self.assertEqual(db.balances[100], 1)

    def test_payment_of_another_users_order_is_not_settled(self):
        db = db_with_order(user_id=555)
        db.balances[555] = 1
        update = self.make_update(user_id=100)
        self.run_payment(update, db)

        self.assertEqual(db.orders["PAY-STARS1"]["status"], payments.STATUS_PENDING)
        self.assertEqual(db.balances[100], 1)
        self.assertEqual(db.balances[555], 1)
        self.assertIn("does not belong", update.message.replies[0])

    def test_unknown_order_asks_for_support(self):
        db = StatefulDB()
        update = self.make_update(FakeSuccessfulPayment(payload="PAY-GHOST"))
        self.run_payment(update, db)
        text = update.message.replies[0]
        self.assertIn("PAY-GHOST", text)
        self.assertIn("administrator", text)

    def test_administrator_is_alerted_about_an_unsettled_payment(self):
        db = StatefulDB()  # the order does not exist -> settlement fails
        bot = FakeBot()
        update = self.make_update(FakeSuccessfulPayment(payload="PAY-GHOST"))
        self.run_payment(update, db, FakeContext([], bot=bot))
        self.assertEqual(bot.sent[0][0], config.ADMIN_USER_ID)
        self.assertIn("PAY-GHOST", bot.sent[0][1])
        self.assertIn("confirmorder", bot.sent[0][1])

    def test_administrator_is_alerted_about_an_amount_mismatch(self):
        db = db_with_order()
        bot = FakeBot()
        update = self.make_update(FakeSuccessfulPayment(amount=1))
        self.run_payment(update, db, FakeContext([], bot=bot))
        self.assertEqual(bot.sent[0][0], config.ADMIN_USER_ID)
        self.assertIn("Nothing was credited", bot.sent[0][1])

    def test_administrator_is_alerted_about_a_foreign_order(self):
        db = db_with_order(user_id=555)
        db.balances[555] = 1
        bot = FakeBot()
        update = self.make_update(user_id=100)
        self.run_payment(update, db, FakeContext([], bot=bot))
        self.assertEqual(bot.sent[0][0], config.ADMIN_USER_ID)
        self.assertIn("belongs to user 555", bot.sent[0][1])

    def test_admin_alert_never_contains_a_bot_token(self):
        db = StatefulDB()
        bot = FakeBot()
        env = dict(STARS_ENV, BOT_TOKEN="123:SECRET-TOKEN")
        update = self.make_update(FakeSuccessfulPayment(payload="PAY-GHOST"))
        self.run_payment(update, db, FakeContext([], bot=bot))
        self.assertNotIn("SECRET-TOKEN", repr(bot.sent))

    def test_update_without_payment_is_ignored(self):
        db = db_with_order()
        update = FakeUpdate()
        update.message.successful_payment = None
        self.run_payment(update, db)
        self.assertEqual(update.message.replies, [])
        self.assertEqual(db.orders["PAY-STARS1"]["status"], payments.STATUS_PENDING)


# ---------------------------------------------------------------------------
# /refundorder with Stars
# ---------------------------------------------------------------------------
class StarsRefundTests(unittest.TestCase):
    def run_refund(self, args, db, bot=None):
        context = FakeContext(args, bot=bot or FakeBot())
        update = FakeUpdate(config.ADMIN_USER_ID)
        with patch.dict(os.environ, STARS_ENV, clear=True):
            asyncio.run(refundorder_command(update, context, db))
        return update, context

    def paid_stars_order(self, **overrides):
        overrides.setdefault("status", payments.STATUS_PAID)
        overrides.setdefault("provider_ref", "CHG-STARS-1")
        return db_with_order(**overrides)

    def test_refund_claws_credits_and_refunds_the_stars(self):
        db = self.paid_stars_order()
        db.balances[100] = 6  # 1 + 5 granted credits
        bot = FakeBot()
        update, context = self.run_refund(["PAY-STARS1"], db, bot)

        self.assertEqual(db.balances[100], 1)
        self.assertEqual(db.orders["PAY-STARS1"]["status"], payments.STATUS_REFUNDED)
        self.assertEqual(bot.refunds, [(100, "CHG-STARS-1")])
        self.assertEqual(db.provider_refunded, ["PAY-STARS1"])
        text = update.message.replies[0]
        self.assertIn("refunded", text)
        self.assertIn("Stars", text)

    def test_credits_are_never_refunded_when_the_user_spent_them(self):
        db = self.paid_stars_order()
        db.balances[100] = 2  # not enough to claw 5 back
        bot = FakeBot()
        update, context = self.run_refund(["PAY-STARS1"], db, bot)

        self.assertEqual(bot.refunds, [])
        self.assertEqual(db.orders["PAY-STARS1"]["status"], payments.STATUS_PAID)
        self.assertIn("manually", update.message.replies[0])

    def test_failed_stars_refund_asks_to_retry(self):
        db = self.paid_stars_order()
        db.balances[100] = 6
        bot = FakeBot(refund_error=RuntimeError("Bad Request: STAR_PAYMENT_INVALID"))
        update, _ = self.run_refund(["PAY-STARS1"], db, bot)

        self.assertEqual(db.provider_refunded, [])
        text = update.message.replies[0]
        self.assertIn("failed", text)
        self.assertIn("/refundorder PAY-STARS1 stars", text)

    def test_buyer_is_notified_about_the_stars_refund(self):
        db = self.paid_stars_order()
        db.balances[100] = 6
        context = FakeContext(["PAY-STARS1"], bot=FakeBot())
        update = FakeUpdate(config.ADMIN_USER_ID)
        with patch.dict(os.environ, STARS_ENV, clear=True):
            asyncio.run(refundorder_command(update, context, db))
        self.assertEqual(context.bot.sent[0][0], 100)
        self.assertIn("refunded", context.bot.sent[0][1])

    def test_buyer_is_notified_that_the_stars_refund_is_pending(self):
        db = self.paid_stars_order()
        db.balances[100] = 6
        bot = FakeBot(refund_error=RuntimeError("Bad Request: STAR_PAYMENT_INVALID"))
        context = FakeContext(["PAY-STARS1"], bot=bot)
        update = FakeUpdate(config.ADMIN_USER_ID)
        with patch.dict(os.environ, STARS_ENV, clear=True):
            asyncio.run(refundorder_command(update, context, db))
        self.assertIn("still being processed", context.bot.sent[0][1])

    def test_already_refunded_charge_counts_as_success(self):
        db = self.paid_stars_order()
        db.balances[100] = 6
        bot = FakeBot(refund_error=RuntimeError("Bad Request: charge already refunded"))
        update, _ = self.run_refund(["PAY-STARS1"], db, bot)

        self.assertEqual(db.provider_refunded, ["PAY-STARS1"])
        self.assertIn("refunded", update.message.replies[0].lower())

    def test_old_python_telegram_bot_is_reported(self):
        db = self.paid_stars_order()
        db.balances[100] = 6
        update, _ = self.run_refund(["PAY-STARS1"], db, NoRefundBot())
        self.assertIn("failed", update.message.replies[0])
        self.assertEqual(db.provider_refunded, [])

    def test_order_without_charge_id_is_reported(self):
        db = self.paid_stars_order(provider_ref=None)
        db.balances[100] = 6
        update, _ = self.run_refund(["PAY-STARS1"], db, FakeBot())
        self.assertIn("charge id", update.message.replies[0])

    def test_retry_refunds_only_the_stars(self):
        db = self.paid_stars_order(status=payments.STATUS_REFUNDED)
        db.balances[100] = 1
        bot = FakeBot()
        update, _ = self.run_refund(["PAY-STARS1", "stars"], db, bot)

        self.assertEqual(bot.refunds, [(100, "CHG-STARS-1")])
        self.assertEqual(db.provider_refunded, ["PAY-STARS1"])
        self.assertEqual(db.balances[100], 1)  # credits untouched
        self.assertIn("Stars were refunded", update.message.replies[0])

    def test_retry_before_the_credit_refund_is_refused(self):
        db = self.paid_stars_order()
        db.balances[100] = 6
        bot = FakeBot()
        update, _ = self.run_refund(["PAY-STARS1", "stars"], db, bot)

        self.assertEqual(bot.refunds, [])
        self.assertEqual(db.balances[100], 6)
        self.assertIn("not refunded", update.message.replies[0])

    def test_retry_of_an_already_provider_refunded_order_is_idempotent(self):
        db = self.paid_stars_order(
            status=payments.STATUS_REFUNDED, refunded_at="2026-01-02T03:04:05"
        )
        bot = FakeBot()
        update, _ = self.run_refund(["PAY-STARS1", "stars"], db, bot)
        self.assertEqual(bot.refunds, [])
        self.assertIn("already refunded", update.message.replies[0])

    def test_retry_on_a_fiat_order_is_refused(self):
        db = db_with_order(
            provider=payments.PROVIDER_TELEGRAM,
            currency="USD",
            amount=100,
            status=payments.STATUS_REFUNDED,
        )
        bot = FakeBot()
        update, _ = self.run_refund(["PAY-STARS1", "stars"], db, bot)
        self.assertEqual(bot.refunds, [])
        self.assertIn("not paid with Telegram Stars", update.message.replies[0])

    def test_manual_refund_does_not_call_telegram(self):
        db = db_with_order(
            provider=payments.PROVIDER_MANUAL,
            currency="USD",
            amount=100,
            status=payments.STATUS_PAID,
        )
        db.balances[100] = 6
        bot = FakeBot()
        update, _ = self.run_refund(["PAY-STARS1"], db, bot)

        self.assertEqual(bot.refunds, [])
        self.assertIn("manually", update.message.replies[0])

    def test_fiat_telegram_refund_points_to_the_provider(self):
        db = db_with_order(
            provider=payments.PROVIDER_TELEGRAM,
            currency="USD",
            amount=100,
            status=payments.STATUS_PAID,
        )
        db.balances[100] = 6
        bot = FakeBot()
        update, _ = self.run_refund(["PAY-STARS1"], db, bot)
        self.assertEqual(bot.refunds, [])
        self.assertIn("BotFather", update.message.replies[0])

    def test_non_admin_cannot_refund(self):
        db = self.paid_stars_order()
        db.balances[100] = 6
        bot = FakeBot()
        update = FakeUpdate(config.ADMIN_USER_ID + 1)
        with patch.dict(os.environ, STARS_ENV, clear=True):
            asyncio.run(refundorder_command(update, FakeContext(["PAY-STARS1"], bot=bot), db))
        self.assertEqual(bot.refunds, [])
        self.assertIn("not authorized", update.message.replies[0].lower())

    def test_usage_message_mentions_the_stars_retry(self):
        db = self.paid_stars_order()
        update = FakeUpdate(config.ADMIN_USER_ID)
        with patch.dict(os.environ, STARS_ENV, clear=True):
            asyncio.run(refundorder_command(update, FakeContext([]), db))
        self.assertIn("stars", update.message.replies[0])


# ---------------------------------------------------------------------------
# /orders, /paystats, /health, /confirmorder
# ---------------------------------------------------------------------------
class StarsAdminAndListingTests(unittest.TestCase):
    def test_orders_shows_stars_amounts_and_provider(self):
        db = db_with_order(status=payments.STATUS_PAID, provider_ref="CHG-STARS-1")
        update = FakeUpdate()
        with patch.dict(os.environ, STARS_ENV, clear=True):
            asyncio.run(orders_command(update, FakeContext([]), db))
        text = update.message.replies[0]
        self.assertIn("PAY-STARS1", text)
        self.assertIn("50 ⭐", text)
        self.assertIn("stars", text)
        self.assertIn("paid", text)

    def test_orders_marks_telegram_refunds(self):
        db = db_with_order(
            status=payments.STATUS_REFUNDED, refunded_at="2026-01-02T03:04:05"
        )
        update = FakeUpdate()
        with patch.dict(os.environ, STARS_ENV, clear=True):
            asyncio.run(orders_command(update, FakeContext([]), db))
        self.assertIn("refunded on Telegram", update.message.replies[0])

    def test_paystats_reports_stars_and_the_provider_breakdown(self):
        db = db_with_order(status=payments.STATUS_PAID, provider_ref="CHG-STARS-1")
        update = FakeUpdate(config.ADMIN_USER_ID)
        with patch.dict(os.environ, STARS_ENV, clear=True):
            asyncio.run(paystats_command(update, FakeContext([]), db))
        text = update.message.replies[0]
        self.assertIn("stars", text)
        self.assertIn("XTR", text)
        self.assertIn("no provider token required", text)
        self.assertIn("stars/XTR paid", text)
        self.assertIn("50 ⭐", text)
        self.assertIn("Telegram Stars are refunded via Telegram", text)

    def test_paystats_does_not_sum_stars_and_fiat_amounts(self):
        db = db_with_order(status=payments.STATUS_PAID)
        db.orders["PAY-FIAT"] = {
            "order_id": "PAY-FIAT",
            "user_id": 100,
            "package_id": "pro",
            "credits": 40,
            "amount": 500,
            "currency": "USD",
            "provider": payments.PROVIDER_MANUAL,
            "status": payments.STATUS_PAID,
            "provider_ref": None,
            "refunded_at": None,
        }
        update = FakeUpdate(config.ADMIN_USER_ID)
        with patch.dict(os.environ, STARS_ENV, clear=True):
            asyncio.run(paystats_command(update, FakeContext([]), db))
        text = update.message.replies[0]
        self.assertIn("mixed currencies", text)
        self.assertIn("stars/XTR paid", text)
        self.assertIn("manual/USD paid", text)

    def test_paystats_shows_the_amount_when_one_currency_is_used(self):
        db = db_with_order(status=payments.STATUS_PAID)
        update = FakeUpdate(config.ADMIN_USER_ID)
        with patch.dict(os.environ, STARS_ENV, clear=True):
            asyncio.run(paystats_command(update, FakeContext([]), db))
        self.assertIn("50 ⭐", update.message.replies[0])

    def test_paystats_marks_stars_as_inactive_for_other_providers(self):
        db = db_with_order(
            provider=payments.PROVIDER_MANUAL, currency="USD", amount=100
        )
        update = FakeUpdate(config.ADMIN_USER_ID)
        with patch.dict(os.environ, MANUAL_ENV, clear=True):
            asyncio.run(paystats_command(update, FakeContext([]), db))
        text = update.message.replies[0]
        self.assertIn("Telegram Stars: not active", text)
        self.assertIn("PAYMENT_PROVIDER=stars", text)

    def test_paystats_never_leaks_the_provider_token(self):
        db = db_with_order()
        update = FakeUpdate(config.ADMIN_USER_ID)
        env = dict(
            STARS_ENV, PAYMENT_PROVIDER="telegram", TELEGRAM_PAYMENT_TOKEN="top-secret"
        )
        with patch.dict(os.environ, env, clear=True):
            asyncio.run(paystats_command(update, FakeContext([]), db))
        self.assertNotIn("top-secret", update.message.replies[0])

    def test_health_reports_stars(self):
        from handlers.admin_commands import health_command

        db = db_with_order()
        update = FakeUpdate(config.ADMIN_USER_ID)
        with patch.dict(os.environ, STARS_ENV, clear=True):
            asyncio.run(health_command(update, FakeContext([]), db))
        text = update.message.replies[0]
        self.assertIn("Telegram Stars", text)
        self.assertIn("XTR", text)
        self.assertIn("no provider token required", text)

    def test_confirmorder_warns_about_stars_orders(self):
        db = db_with_order()
        update = FakeUpdate(config.ADMIN_USER_ID)
        context = FakeContext(["PAY-STARS1"])
        with patch.dict(os.environ, STARS_ENV, clear=True):
            asyncio.run(confirmorder_command(update, context, db))
        text = update.message.replies[0]
        self.assertIn("settles automatically", text)
        self.assertIn("confirmed", text)
        self.assertEqual(db.orders["PAY-STARS1"]["status"], payments.STATUS_PAID)
        self.assertEqual(db.balances[100], 6)

    def test_confirmorder_warning_is_not_shown_for_manual_orders(self):
        db = db_with_order(
            provider=payments.PROVIDER_MANUAL, currency="USD", amount=100
        )
        update = FakeUpdate(config.ADMIN_USER_ID)
        with patch.dict(os.environ, MANUAL_ENV, clear=True):
            asyncio.run(confirmorder_command(update, FakeContext(["PAY-STARS1"]), db))
        self.assertNotIn("settles automatically", update.message.replies[0])

    def test_setpackages_accepts_stars_prices(self):
        db = StatefulDB()
        update = FakeUpdate(config.ADMIN_USER_ID)
        raw = '[{"id": "a", "credits": 3, "price": 900, "stars": 400}]'
        asyncio.run(setpackages_command(update, FakeContext([raw]), db))
        stored = payments.normalize_packages(db.settings[payments.PACKAGES_SETTING_KEY])
        self.assertEqual(stored[0]["stars"], 400)

    def test_setpackages_help_documents_the_stars_price(self):
        update = FakeUpdate(config.ADMIN_USER_ID)
        with patch.dict(os.environ, STARS_ENV, clear=True):
            asyncio.run(setpackages_command(update, FakeContext([]), StatefulDB()))
        self.assertIn("stars", update.message.replies[0])

    def test_resetpackages_lists_stars_prices(self):
        db = StatefulDB()
        update = FakeUpdate(config.ADMIN_USER_ID)
        with patch.dict(os.environ, STARS_ENV, clear=True):
            asyncio.run(resetpackages_command(update, FakeContext([]), db))
        self.assertIn("⭐", update.message.replies[0])


# ---------------------------------------------------------------------------
# Pre-flight script (no API calls)
# ---------------------------------------------------------------------------
class StarsSmokeScriptTests(unittest.TestCase):
    def build_report(self, package_id=""):
        import importlib.util
        from pathlib import Path

        path = Path(__file__).resolve().parent.parent / "scripts" / "stars_smoke_test.py"
        spec = importlib.util.spec_from_file_location("stars_smoke_test", path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module.build_report(package_id)

    def test_report_shows_the_stars_configuration(self):
        with patch.dict(os.environ, STARS_ENV, clear=True):
            report = self.build_report()
        self.assertIn("XTR", report)
        self.assertIn("50 ⭐", report)
        self.assertIn("provider_token: ''", report)
        self.assertIn("starter", report)

    def test_report_never_contains_a_provider_token(self):
        env = dict(STARS_ENV, TELEGRAM_PAYMENT_TOKEN="super-secret-token")
        with patch.dict(os.environ, env, clear=True):
            report = self.build_report("starter")
        self.assertNotIn("super-secret-token", report)

    def test_report_of_an_unknown_package_is_readable(self):
        with patch.dict(os.environ, STARS_ENV, clear=True):
            self.assertIn("Unknown package", self.build_report("ghost"))


# ---------------------------------------------------------------------------
# Database layer (scripted cursor, no MySQL needed)
# ---------------------------------------------------------------------------
class ScriptedCursor:
    def __init__(self, order=None, rowcounts=None, rows=None, columns=None, raises=None):
        self.order = order
        self.rowcounts = list(rowcounts or [])
        self.rows = list(rows or [])
        self.columns = columns
        self.raises = raises
        self.executed = []
        self.rowcount = 0
        self._select_pending = False

    def execute(self, sql, params=None):
        sql = " ".join(sql.split())
        self.executed.append((sql, params))
        if self.raises:
            raise self.raises
        if sql.startswith("SELECT") or sql.startswith("SHOW"):
            self._select_pending = True
            self.rowcount = 1 if (self.order or self.columns) else 0
        else:
            self._select_pending = False
            self.rowcount = self.rowcounts.pop(0) if self.rowcounts else 1

    def fetchone(self):
        if self._select_pending:
            self._select_pending = False
            return self.order or self.columns
        return None

    def fetchall(self):
        return list(self.rows)

    def close(self):
        pass

    def updates(self):
        return [entry for entry in self.executed if entry[0].startswith("UPDATE")]


def make_db(cursor, columns=None):
    db = MySQLDatabase.__new__(MySQLDatabase)
    db.user_exists = lambda user_id: True  # type: ignore[method-assign]

    @contextmanager
    def _managed_cursor(dict_cursor=False):
        yield cursor

    @contextmanager
    def _transaction_cursor(dict_cursor=False):
        yield cursor

    db._managed_cursor = _managed_cursor  # type: ignore[method-assign]
    db._transaction_cursor = _transaction_cursor  # type: ignore[method-assign]
    return db


class StarsDatabaseTests(unittest.TestCase):
    def test_stars_order_is_stored_with_xtr(self):
        cursor = ScriptedCursor()
        db = make_db(cursor)
        order_id = db.create_payment_order(
            100, "starter", 5, 50, "XTR", "stars", order_id="PAY-STARS1"
        )
        self.assertEqual(order_id, "PAY-STARS1")
        sql, params = cursor.executed[0]
        self.assertIn("INSERT INTO payment_orders", sql)
        self.assertEqual(
            params,
            ("PAY-STARS1", 100, "starter", 5, 50, "XTR", "stars", payments.STATUS_PENDING),
        )

    def test_settling_stores_the_telegram_charge_id(self):
        order = stars_order()
        cursor = ScriptedCursor(order=order)
        db = make_db(cursor)
        self.assertEqual(
            db.mark_payment_order_paid("PAY-STARS1", provider_ref="CHG-STARS-1"),
            payments.RESULT_GRANTED,
        )
        updates = cursor.updates()
        self.assertIn("UPDATE payment_orders", updates[0][0])
        self.assertEqual(
            updates[0][1],
            (payments.STATUS_PAID, "CHG-STARS-1", "PAY-STARS1", payments.STATUS_PENDING),
        )
        self.assertEqual(updates[1][1], (5, 100))

    def test_already_paid_stars_order_is_not_credited_twice(self):
        cursor = ScriptedCursor(order=stars_order(status=payments.STATUS_PAID))
        db = make_db(cursor)
        self.assertEqual(
            db.mark_payment_order_paid("PAY-STARS1", provider_ref="CHG-STARS-1"),
            payments.RESULT_ALREADY_PAID,
        )
        self.assertEqual(cursor.updates(), [])

    def test_provider_refund_marker_is_stored(self):
        cursor = ScriptedCursor()
        db = make_db(cursor)
        self.assertTrue(db.mark_payment_order_provider_refunded("PAY-STARS1"))
        sql, params = cursor.executed[0]
        self.assertIn("UPDATE payment_orders SET refunded_at = NOW()", sql)
        self.assertEqual(params, ("PAY-STARS1",))

    def test_provider_refund_marker_of_unknown_order_is_false(self):
        cursor = ScriptedCursor(rowcounts=[0])
        self.assertFalse(make_db(cursor).mark_payment_order_provider_refunded("PAY-X"))

    def test_provider_refund_marker_survives_errors(self):
        cursor = ScriptedCursor(raises=RuntimeError("boom"))
        self.assertFalse(make_db(cursor).mark_payment_order_provider_refunded("PAY-X"))

    def test_provider_stats_are_grouped(self):
        cursor = ScriptedCursor(
            rows=[
                {
                    "provider": "stars",
                    "currency": "XTR",
                    "status": "paid",
                    "count": 2,
                    "amount": 150,
                    "credits": 10,
                }
            ]
        )
        stats = make_db(cursor).get_payment_stats_by_provider()
        self.assertEqual(
            stats,
            [
                {
                    "provider": "stars",
                    "currency": "XTR",
                    "status": "paid",
                    "count": 2,
                    "amount": 150,
                    "credits": 10,
                }
            ],
        )
        sql = cursor.executed[0][0]
        self.assertIn("GROUP BY provider, currency, status", sql)

    def test_provider_stats_survive_errors(self):
        cursor = ScriptedCursor(raises=RuntimeError("boom"))
        self.assertEqual(make_db(cursor).get_payment_stats_by_provider(), [])

    def test_order_row_formats_the_refund_timestamp(self):
        row = stars_order(
            created_at=datetime.datetime(2026, 1, 1, 10, 0, 0),
            paid_at=datetime.datetime(2026, 1, 1, 10, 5, 0),
            refunded_at=datetime.datetime(2026, 1, 2, 11, 0, 0),
        )
        cursor = ScriptedCursor(order=row)
        order = make_db(cursor).get_payment_order("PAY-STARS1")
        self.assertEqual(order["refunded_at"], "2026-01-02T11:00:00")
        self.assertEqual(order["paid_at"], "2026-01-01T10:05:00")

    def test_missing_refunded_at_column_is_added(self):
        cursor = ScriptedCursor(columns=None)
        db = make_db(cursor)
        self.assertTrue(db._ensure_column(cursor, "payment_orders", "refunded_at", "DATETIME NULL"))
        statements = [sql for sql, _ in cursor.executed]
        self.assertTrue(statements[0].startswith("SHOW COLUMNS FROM payment_orders"))
        self.assertIn("ALTER TABLE payment_orders ADD COLUMN refunded_at DATETIME NULL", statements[1])

    def test_existing_column_is_not_added_again(self):
        cursor = ScriptedCursor(columns={"Field": "refunded_at"})
        db = make_db(cursor)
        self.assertFalse(db._ensure_column(cursor, "payment_orders", "refunded_at", "DATETIME NULL"))
        self.assertEqual(len(cursor.executed), 1)

    def test_migration_failure_does_not_raise(self):
        cursor = ScriptedCursor(raises=RuntimeError("permission denied"))
        db = make_db(cursor)
        self.assertFalse(db._ensure_column(cursor, "payment_orders", "refunded_at", "DATETIME NULL"))


if __name__ == "__main__":
    unittest.main()
