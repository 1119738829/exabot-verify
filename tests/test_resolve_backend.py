"""The program named in the user's link decides docUpload or emailLoop."""
import unittest

from utils.sheerid_base import BaseSheerIDVerifier

YOUTUBE = "633f45d7295c0551ab43b87a"
GEMINI = "67c8c14f5f17a83b745e3f82"
LINK = f"https://services.sheerid.com/verify/{YOUTUBE}/?verificationId=abc"


class RecordingVerifier(BaseSheerIDVerifier):
    def __init__(self, program_id=GEMINI):
        super().__init__(verification_id="abc", program_id=program_id)
        self.config_read_for = []

    def fetch_program_configuration(self, program_id=None):
        self.config_read_for.append(program_id)
        return {"docUploadEnabled": True, "emailLoopEnabled": True}


class ResolveBackendTests(unittest.TestCase):
    def tearDown(self):
        pass

    def test_link_program_id_replaces_the_configured_one(self):
        verifier = RecordingVerifier()
        try:
            backend = verifier.resolve_backend(YOUTUBE, referer=LINK)
        finally:
            verifier.close()

        self.assertEqual(backend, "docUpload")
        self.assertEqual(verifier.program_id, YOUTUBE)
        self.assertEqual(verifier.config_read_for, [YOUTUBE])
        self.assertIn(YOUTUBE, verifier._display_url)

    def test_link_program_id_is_read_from_the_referer(self):
        verifier = RecordingVerifier()
        try:
            verifier.resolve_backend(None, referer=LINK)
        finally:
            verifier.close()

        self.assertEqual(verifier.program_id, YOUTUBE)

    def test_configuration_program_id_wins_when_the_link_has_none(self):
        verifier = RecordingVerifier()
        try:
            verifier.resolve_backend(
                None, referer="https://services.sheerid.com/verify/?verificationId=abc"
            )
        finally:
            verifier.close()

        self.assertEqual(verifier.program_id, GEMINI)


if __name__ == "__main__":
    unittest.main()
