"""Tests that every command (including the payment process) is registered."""
import unittest

from telegram.ext import Application, MessageHandler, PreCheckoutQueryHandler, filters

from bot import register_handlers


class FakeDB:
    """Registration only stores the db reference; no methods are called."""


def build_application():
    application = Application.builder().token("123456:TEST-TOKEN").build()
    register_handlers(application, FakeDB())
    return application


def registered_commands(application):
    commands = set()
    for group in application.handlers.values():
        for handler in group:
            # PTB stores command names lowercased
            commands.update(str(command).lower() for command in getattr(handler, "commands", set()))
    return commands


def all_registered_handlers(application):
    return [
        handler
        for group in application.handlers.values()
        for handler in group
    ]


class RegistrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.application = build_application()

    def test_payment_commands_are_registered(self):
        commands = registered_commands(self.application)
        for command in (
            "buy",
            "orders",
            "confirmorder",
            "cancelorder",
            "refundorder",
            "paystats",
            "setpackages",
            "resetpackages",
        ):
            self.assertIn(command, commands)

    def test_existing_commands_are_still_registered(self):
        commands = registered_commands(self.application)
        for command in (
            "start",
            "help",
            "balance",
            "qd",
            "invite",
            "use",
            "history",
            "verify",
            "verify2",
            "verify3",
            "verify4",
            "verify5",
            "verify6",
            "verify7",
            "getv4code",
            "check",
            "addbalance",
            "block",
            "genkey",
            "listkeys",
            "broadcast",
            "programs",
            "health",
            "setprogram",
            "resetprogram",
        ):
            self.assertIn(command, commands)

    def test_telegram_payment_handlers_are_registered(self):
        handlers = all_registered_handlers(self.application)
        self.assertTrue(any(isinstance(h, PreCheckoutQueryHandler) for h in handlers))
        self.assertTrue(any(isinstance(h, MessageHandler) for h in handlers))

    def test_payment_handlers_are_unique(self):
        handlers = all_registered_handlers(self.application)
        # One text handler answers /verify7's questions; the payment handler
        # only matches SUCCESSFUL_PAYMENT, so both are needed.
        self.assertEqual(sum(isinstance(h, PreCheckoutQueryHandler) for h in handlers), 1)
        self.assertEqual(
            sum(
                isinstance(h, MessageHandler) and h.filters is filters.SUCCESSFUL_PAYMENT
                for h in handlers
            ),
            1,
        )


if __name__ == "__main__":
    unittest.main()
