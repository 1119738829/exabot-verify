"""Integration tests: every platform verifier uses the registry program ID and solver."""
import os
import unittest

from utils import platforms
from utils.captcha_solver import get_solver

from Boltnew.sheerid_verifier import SheerIDVerifier as BoltnewVerifier
from k12.sheerid_verifier import SheerIDVerifier as K12Verifier
from military.sheerid_verifier import SheerIDVerifier as MilitaryVerifier
from one.sheerid_verifier import SheerIDVerifier as OneVerifier
from spotify.sheerid_verifier import SheerIDVerifier as SpotifyVerifier
from youtube.sheerid_verifier import SheerIDVerifier as YouTubeVerifier


VERIFIERS = (
    ("one", OneVerifier, "6929436b50d7dc18638890d0"),
    ("k12", K12Verifier, "6929436b50d7dc18638890d0"),
    ("spotify", SpotifyVerifier, "6929436b50d7dc18638890d0"),
    ("youtube", YouTubeVerifier, "6929436b50d7dc18638890d0"),
    ("military", MilitaryVerifier, "6929436b50d7dc18638890d0"),
)


class PlatformVerifierTests(unittest.TestCase):
    def test_verifiers_use_the_registry_program_id(self):
        for key, verifier_class, verification_id in VERIFIERS:
            with self.subTest(platform=key):
                verifier = verifier_class(verification_id)
                try:
                    self.assertEqual(
                        verifier.program_id, platforms.get_program_id(key)
                    )
                    self.assertTrue(platforms.is_valid_program_id(verifier.program_id))
                finally:
                    verifier.close()

    def test_verifiers_share_the_platform_solver(self):
        for key, verifier_class, verification_id in VERIFIERS:
            with self.subTest(platform=key):
                verifier = verifier_class(verification_id)
                try:
                    self.assertIs(verifier.captcha_solver, get_solver(key))
                finally:
                    verifier.close()

    def test_environment_override_is_applied_to_new_verifiers(self):
        env_name = "SHEERID_PROGRAM_ID_SPOTIFY"
        previous = os.environ.get(env_name)
        os.environ[env_name] = "63fd266996552d469aea40e1"
        try:
            verifier = SpotifyVerifier("6929436b50d7dc18638890d0")
            try:
                self.assertEqual(verifier.program_id, "63fd266996552d469aea40e1")
            finally:
                verifier.close()
        finally:
            if previous is None:
                os.environ.pop(env_name, None)
            else:
                os.environ[env_name] = previous

    def test_bolt_verifier_uses_the_registry_program_id(self):
        verifier = BoltnewVerifier(
            "https://services.sheerid.com/verify/bolt-teacher/?externalUserId=u1"
        )
        try:
            self.assertEqual(verifier.program_id, platforms.get_program_id("bolt"))
        finally:
            verifier.close()


if __name__ == "__main__":
    unittest.main()