"""Tests for the platform administration commands (/programs, /setprogram, /resetprogram)."""
import asyncio
import unittest

import config
from handlers.admin_commands import (
    health_command,
    programs_command,
    resetprogram_command,
    setprogram_command,
)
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
    def __init__(self):
        self.settings = {}

    def get_user(self, user_id):
        return {"user_id": user_id, "balance": 5}

    def set_setting(self, key, value):
        self.settings[key] = value
        return True

    def delete_setting(self, key):
        self.settings.pop(key, None)
        return True


class ProgramsCommandTests(unittest.TestCase):
    def tearDown(self):
        for platform in platforms.all_platforms():
            platforms.clear_program_override(platform.key)

    def test_status_lists_every_platform(self):
        update = FakeUpdate(config.ADMIN_USER_ID)
        asyncio.run(programs_command(update, FakeContext([]), FakeDB()))
        text = update.message.replies[0]
        for platform in platforms.all_platforms():
            self.assertIn(platform.command, text)
            self.assertIn(platform.name, text)

    def test_non_admin_is_rejected(self):
        update = FakeUpdate(config.ADMIN_USER_ID + 1)
        asyncio.run(programs_command(update, FakeContext([]), FakeDB()))
        self.assertIn("not authorized", update.message.replies[0].lower())

    def test_setprogram_stores_and_applies_override(self):
        db = FakeDB()
        update = FakeUpdate(config.ADMIN_USER_ID)
        asyncio.run(
            setprogram_command(
                update, FakeContext(["spotify", "68d47554aa292d20b9bec8f7"]), db
            )
        )
        self.assertIn("updated", update.message.replies[0].lower())
        self.assertEqual(
            db.settings["SHEERID_PROGRAM_ID_SPOTIFY"], "68d47554aa292d20b9bec8f7"
        )
        program_id, source = platforms.resolve_program_id("spotify")
        self.assertEqual(program_id, "68d47554aa292d20b9bec8f7")
        self.assertEqual(source, "override")

    def test_setprogram_accepts_command_alias(self):
        db = FakeDB()
        update = FakeUpdate(config.ADMIN_USER_ID)
        asyncio.run(
            setprogram_command(
                update, FakeContext(["/verify6", "68d47554aa292d20b9bec8f7"]), db
            )
        )
        self.assertIn("SHEERID_PROGRAM_ID_MILITARY", db.settings)

    def test_setprogram_rejects_invalid_program_id(self):
        db = FakeDB()
        update = FakeUpdate(config.ADMIN_USER_ID)
        asyncio.run(setprogram_command(update, FakeContext(["spotify", "abc"]), db))
        self.assertIn("invalid", update.message.replies[0].lower())
        self.assertEqual(db.settings, {})

    def test_setprogram_rejects_unknown_platform(self):
        db = FakeDB()
        update = FakeUpdate(config.ADMIN_USER_ID)
        asyncio.run(
            setprogram_command(
                update, FakeContext(["unknown", "68d47554aa292d20b9bec8f7"]), db
            )
        )
        self.assertIn("unknown platform", update.message.replies[0].lower())
        self.assertEqual(db.settings, {})

    def test_setprogram_requires_arguments(self):
        update = FakeUpdate(config.ADMIN_USER_ID)
        asyncio.run(setprogram_command(update, FakeContext([]), FakeDB()))
        self.assertIn("usage", update.message.replies[0].lower())

    def test_resetprogram_removes_override(self):
        db = FakeDB()
        platforms.set_program_override("one", "67c8c14f5f17a83b745e3f82")
        update = FakeUpdate(config.ADMIN_USER_ID)
        asyncio.run(resetprogram_command(update, FakeContext(["one"]), db))
        self.assertNotIn("SHEERID_PROGRAM_ID_ONE", db.settings)
        self.assertEqual(platforms.resolve_program_id("one")[1], "default")

    def test_non_admin_cannot_change_program_ids(self):
        db = FakeDB()
        update = FakeUpdate(config.ADMIN_USER_ID + 1)
        asyncio.run(
            setprogram_command(
                update, FakeContext(["one", "67c8c14f5f17a83b745e3f82"]), db
            )
        )
        self.assertIn("not authorized", update.message.replies[0].lower())
        self.assertEqual(db.settings, {})


class HealthCommandTests(unittest.TestCase):
    def test_health_reports_database_and_captcha(self):
        update = FakeUpdate(config.ADMIN_USER_ID)
        asyncio.run(health_command(update, FakeContext([]), FakeDB()))
        text = update.message.replies[0]
        self.assertIn("Database", text)
        self.assertIn("CAPTCHA", text)
        self.assertIn("Concurrency", text)

    def test_non_admin_is_rejected(self):
        update = FakeUpdate(config.ADMIN_USER_ID + 1)
        asyncio.run(health_command(update, FakeContext([]), FakeDB()))
        self.assertIn("not authorized", update.message.replies[0].lower())


if __name__ == "__main__":
    unittest.main()