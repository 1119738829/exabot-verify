"""Tests for URL parsing and concurrency helpers."""
import asyncio
import os
import unittest

from Boltnew.sheerid_verifier import SheerIDVerifier as BoltnewVerifier
from utils import concurrency


class BoltnewParserTests(unittest.TestCase):
    def test_parse_external_user_id(self):
        url = (
            "https://services.sheerid.com/verify/bolt-teacher/"
            "?externalUserId=user-42&other=1"
        )
        self.assertEqual(BoltnewVerifier.parse_external_user_id(url), "user-42")

    def test_parse_external_user_id_missing(self):
        self.assertIsNone(BoltnewVerifier.parse_external_user_id("https://x.example/"))

    def test_parse_verification_id(self):
        url = "https://services.sheerid.com/verify/x/?verificationId=deadbeefcafe"
        self.assertEqual(BoltnewVerifier.parse_verification_id(url), "deadbeefcafe")


class ConcurrencyTests(unittest.TestCase):
    def test_semaphore_cached_per_type(self):
        async def scenario():
            a1 = concurrency.get_verification_semaphore("unit_test_type")
            a2 = concurrency.get_verification_semaphore("unit_test_type")
            b = concurrency.get_verification_semaphore("unit_test_other")
            self.assertIs(a1, a2)
            self.assertIsNot(a1, b)

        asyncio.run(scenario())

    def test_semaphore_limit_positive(self):
        async def scenario():
            sem = concurrency.get_verification_semaphore("unit_test_limit")
            stats = concurrency.get_concurrency_stats()["unit_test_limit"]
            self.assertGreaterEqual(stats["limit"], 1)
            self.assertEqual(stats["in_use"], 0)
            async with sem:
                stats = concurrency.get_concurrency_stats()["unit_test_limit"]
                self.assertEqual(stats["in_use"], 1)

        asyncio.run(scenario())

    def test_military_type_is_known(self):
        self.assertIn("chatgpt_military", concurrency._KNOWN_VERIFICATION_TYPES)

    def test_default_limit_for_unknown_type(self):
        self.assertGreaterEqual(concurrency._default_limit_for("unknown_type"), 1)

    def test_env_override_for_specific_type(self):
        os.environ["VERIFY_CONCURRENCY_UNIT_TEST_TYPE"] = "2"
        try:
            self.assertEqual(concurrency._default_limit_for("unit_test_type"), 2)
        finally:
            os.environ.pop("VERIFY_CONCURRENCY_UNIT_TEST_TYPE", None)

    def test_invalid_env_override_is_ignored(self):
        os.environ["VERIFY_CONCURRENCY_UNIT_TEST_TYPE"] = "not-a-number"
        try:
            self.assertGreaterEqual(concurrency._default_limit_for("unit_test_type"), 1)
        finally:
            os.environ.pop("VERIFY_CONCURRENCY_UNIT_TEST_TYPE", None)


if __name__ == "__main__":
    unittest.main()
