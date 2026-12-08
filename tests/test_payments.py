"""Tests for the payment process helpers (packages, providers, pricing)."""
import os
import re
import unittest
from unittest.mock import patch

from utils import payments


class ProviderTests(unittest.TestCase):
    def test_aliases_are_normalized(self):
        self.assertEqual(payments.normalize_provider("Telegram"), "telegram")
        self.assertEqual(payments.normalize_provider("bank"), "manual")
        self.assertEqual(payments.normalize_provider("none"), "disabled")

    def test_unknown_provider_is_disabled(self):
        self.assertEqual(payments.normalize_provider("stripe!"), "disabled")

    def test_default_provider_is_manual(self):
        with patch.dict(os.environ, {}, clear=True):
            self.assertEqual(payments.get_provider(), payments.PROVIDER_MANUAL)

    def test_env_provider_is_read(self):
        with patch.dict(os.environ, {"PAYMENT_PROVIDER": "telegram"}, clear=True):
            self.assertEqual(payments.get_provider(), payments.PROVIDER_TELEGRAM)

    def test_readiness_per_provider(self):
        with patch.dict(os.environ, {"PAYMENT_PROVIDER": "manual"}, clear=True):
            self.assertTrue(payments.is_payment_ready())
        with patch.dict(os.environ, {"PAYMENT_PROVIDER": "disabled"}, clear=True):
            self.assertFalse(payments.is_payment_ready())
        with patch.dict(os.environ, {"PAYMENT_PROVIDER": "telegram"}, clear=True):
            # Telegram payments need a provider token
            self.assertFalse(payments.is_payment_ready())
        with patch.dict(
            os.environ,
            {"PAYMENT_PROVIDER": "telegram", "TELEGRAM_PAYMENT_TOKEN": "tok"},
            clear=True,
        ):
            self.assertTrue(payments.is_payment_ready())


class CurrencyTests(unittest.TestCase):
    def test_currency_is_uppercased(self):
        with patch.dict(os.environ, {"PAYMENT_CURRENCY": "eur"}, clear=True):
            self.assertEqual(payments.get_currency(), "EUR")

    def test_invalid_currency_falls_back_to_usd(self):
        with patch.dict(os.environ, {"PAYMENT_CURRENCY": "EURO"}, clear=True):
            self.assertEqual(payments.get_currency(), "USD")

    def test_format_price(self):
        self.assertEqual(payments.format_price(250, "USD"), "USD 2.50")
        self.assertEqual(payments.format_price(0, "EUR"), "EUR 0.00")
        self.assertEqual(payments.format_price("bad", "USD"), "USD ?")


class PackageParsingTests(unittest.TestCase):
    def test_valid_json_string_is_parsed(self):
        raw = '[{"id": "a", "name": "A", "credits": 5, "price": 100}]'
        packages = payments.normalize_packages(raw)
        self.assertEqual(
            packages,
            [{"id": "a", "name": "A", "credits": 5, "price": 100, "stars": 50}],
        )

    def test_invalid_json_returns_empty(self):
        self.assertEqual(payments.normalize_packages("not json"), [])

    def test_non_list_returns_empty(self):
        self.assertEqual(payments.normalize_packages('{"id": "a"}'), [])

    def test_invalid_entries_are_dropped_not_fatal(self):
        raw = (
            '[{"id": "ok", "credits": 5, "price": 100},'
            ' {"id": "bad id!", "credits": 5, "price": 100},'
            ' {"id": "neg", "credits": -1, "price": 100},'
            ' {"id": "str", "credits": "x", "price": 100},'
            ' "not-an-object"]'
        )
        packages = payments.normalize_packages(raw)
        self.assertEqual([p["id"] for p in packages], ["ok"])

    def test_duplicate_ids_keep_first(self):
        raw = (
            '[{"id": "a", "credits": 1, "price": 10},'
            ' {"id": "a", "credits": 9, "price": 90}]'
        )
        packages = payments.normalize_packages(raw)
        self.assertEqual(len(packages), 1)
        self.assertEqual(packages[0]["credits"], 1)

    def test_package_count_is_capped(self):
        raw = "[" + ",".join(
            '{"id": "p%d", "credits": 1, "price": 10}' % i
            for i in range(payments.MAX_PACKAGES + 5)
        ) + "]"
        self.assertEqual(len(payments.normalize_packages(raw)), payments.MAX_PACKAGES)

    def test_missing_name_defaults_to_id(self):
        packages = payments.normalize_packages('[{"id": "a", "credits": 1, "price": 10}]')
        self.assertEqual(packages[0]["name"], "a")

    def test_parse_packages_raises_readable_errors(self):
        with self.assertRaises(ValueError) as ctx:
            payments.parse_packages("oops")
        self.assertIn("JSON", str(ctx.exception))

        with self.assertRaises(ValueError):
            payments.parse_packages('{"id": "a"}')

        with self.assertRaises(ValueError):
            payments.parse_packages("[]")

        with self.assertRaises(ValueError):
            payments.parse_packages('[{"id": "bad id", "credits": 1, "price": 1}]')

    def test_parse_packages_accepts_valid_list(self):
        packages = payments.parse_packages('[{"id": "a", "credits": 3, "price": 900}]')
        self.assertEqual(packages[0]["id"], "a")


class PackageResolutionTests(unittest.TestCase):
    def test_defaults_used_without_env_or_db(self):
        with patch.dict(os.environ, {}, clear=True):
            packages = payments.get_packages()
            self.assertEqual(packages, payments.DEFAULT_PACKAGES)
            self.assertEqual(payments.get_packages_source(), "default")

    def test_env_overrides_defaults(self):
        raw = '[{"id": "env-pack", "credits": 7, "price": 700}]'
        with patch.dict(os.environ, {"PAYMENT_PACKAGES": raw}, clear=True):
            self.assertEqual(payments.get_packages()[0]["id"], "env-pack")
            self.assertEqual(payments.get_packages_source(), "env")

    def test_db_override_wins_over_env(self):
        class FakeDB:
            def get_setting(self, key):
                self.key = key
                return '[{"id": "db-pack", "credits": 9, "price": 900}]'

        db = FakeDB()
        with patch.dict(os.environ, {"PAYMENT_PACKAGES": '[{"id": "e", "credits": 1, "price": 1}]'}, clear=True):
            self.assertEqual(payments.get_packages(db=db)[0]["id"], "db-pack")
            self.assertEqual(payments.get_packages_source(db=db), "override")
        self.assertEqual(db.key, payments.PACKAGES_SETTING_KEY)

    def test_invalid_db_override_falls_back(self):
        class FakeDB:
            def get_setting(self, key):
                return "broken json"

        with patch.dict(os.environ, {}, clear=True):
            packages = payments.get_packages(db=FakeDB())
            self.assertEqual(packages, payments.DEFAULT_PACKAGES)

    def test_get_package_is_case_insensitive(self):
        with patch.dict(os.environ, {}, clear=True):
            self.assertIsNotNone(payments.get_package("STARTER"))
            self.assertIsNone(payments.get_package("nope"))
            self.assertIsNone(payments.get_package(""))


class OrderHelpersTests(unittest.TestCase):
    def test_order_id_format(self):
        order_id = payments.generate_order_id()
        self.assertRegex(order_id, re.compile(r"^PAY-[0-9A-F]{10}$"))

    def test_order_ids_are_unique(self):
        ids = {payments.generate_order_id() for _ in range(50)}
        self.assertEqual(len(ids), 50)

    def test_invoice_kwargs(self):
        package = {"id": "a", "name": "A", "credits": 5, "price": 123}
        with patch.dict(
            os.environ,
            {
                "PAYMENT_CURRENCY": "USD",
                "TELEGRAM_PAYMENT_TOKEN": "secret-token",
            },
            clear=True,
        ):
            kwargs = payments.build_invoice_kwargs(package, "PAY-ABC")
        self.assertEqual(kwargs["payload"], "PAY-ABC")
        self.assertEqual(kwargs["provider_token"], "secret-token")
        self.assertEqual(kwargs["currency"], "USD")
        self.assertEqual(kwargs["prices"][0].amount, 123)
        self.assertIn("5 credit", kwargs["prices"][0].label)


class DescribeTests(unittest.TestCase):
    def test_describe_packages_lists_ids_and_prices(self):
        with patch.dict(os.environ, {"PAYMENT_CURRENCY": "USD"}, clear=True):
            text = payments.describe_packages()
        self.assertIn("/buy starter", text)
        self.assertIn("USD 1.00", text)
        self.assertIn("/orders", text)

    def test_status_never_contains_the_provider_token(self):
        with patch.dict(
            os.environ,
            {
                "PAYMENT_PROVIDER": "telegram",
                "TELEGRAM_PAYMENT_TOKEN": "super-secret-token",
            },
            clear=True,
        ):
            status = payments.describe_payment_status()
        self.assertTrue(status["ready"])
        self.assertTrue(status["token_set"])
        self.assertNotIn("super-secret-token", repr(status))

    def test_status_reports_source_and_provider(self):
        with patch.dict(os.environ, {"PAYMENT_PROVIDER": "disabled"}, clear=True):
            status = payments.describe_payment_status()
        self.assertEqual(status["provider"], "disabled")
        self.assertFalse(status["ready"])
        self.assertEqual(status["packages_source"], "default")


if __name__ == "__main__":
    unittest.main()
