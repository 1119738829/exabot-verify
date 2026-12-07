"""Telegram Bot Entry Point"""
import asyncio
import logging
import signal
from functools import partial
from typing import Optional

from telegram.ext import Application, CommandHandler

from config import BOT_TOKEN
from database_mysql import Database
from handlers.user_commands import (
    start_command,
    about_command,
    help_command,
    balance_command,
    checkin_command,
    invite_command,
    use_command,
    history_command,
)
from handlers.verify_commands import (
    verify_command,
    verify2_command,
    verify3_command,
    verify4_command,
    verify5_command,
    verify6_command,
    getV4Code_command,
    check_command,
)
from handlers.admin_commands import (
    addbalance_command,
    block_command,
    white_command,
    blacklist_command,
    genkey_command,
    listkeys_command,
    broadcast_command,
    programs_command,
    setprogram_command,
    resetprogram_command,
    health_command,
)
from utils import platforms
from utils.captcha_solver import reset_solver_cache
from utils.concurrency import start_load_monitoring, stop_load_monitoring

# Configure logging
logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    level=logging.INFO,
)
logger = logging.getLogger(__name__)


async def post_init(application: Application) -> None:
    """Initialize background tasks after application startup."""
    await start_load_monitoring()


async def post_shutdown(application: Application) -> None:
    """Clean up background tasks on application shutdown."""
    await stop_load_monitoring()


async def error_handler(update: object, context) -> None:
    """Global error handler."""
    logger.exception("Exception while handling an update: %s", context.error, exc_info=context.error)


async def _async_main() -> None:
    """Async main entry point."""
    if not BOT_TOKEN:
        raise SystemExit(
            "BOT_TOKEN is not configured. Set the BOT_TOKEN environment variable "
            "(e.g. in .env) and restart the bot."
        )

    db: Optional[Database] = None
    application: Optional[Application] = None

    try:
        db = Database()

        # Load program ID overrides stored in the database (set via /setprogram)
        try:
            stored_settings = db.get_settings()
            applied = platforms.sync_overrides_from_settings(stored_settings)
            if applied:
                logger.info("Loaded %s program ID override(s) from the database", applied)
        except Exception as e:
            logger.warning("Failed to load stored program ID overrides: %s", e)

        # Warn about platforms with a missing or malformed program ID
        for info in platforms.describe_platforms():
            if not info["valid_program_id"]:
                logger.warning(
                    "Platform %s (%s) has an invalid programId (%r); "
                    "set %s in .env or use /setprogram",
                    info["key"],
                    info["command"],
                    info["program_id"],
                    info["program_id_env"],
                )

        # Report the CAPTCHA auto-solving state (API keys are never logged)
        for info in platforms.describe_platforms():
            service = info["captcha_service"]
            if service == "(disabled)":
                continue
            if info["captcha_api_key_set"] and info["captcha_sitekey_set"]:
                logger.info(
                    "CAPTCHA auto-solving ready for %s (service=%s)", info["key"], service
                )
            else:
                missing = []
                if not info["captcha_api_key_set"]:
                    missing.append("API key")
                if not info["captcha_sitekey_set"]:
                    missing.append("site key")
                logger.warning(
                    "CAPTCHA service %s is configured for %s but the %s is missing; "
                    "users will have to pass a manual CAPTCHA token",
                    service,
                    info["key"],
                    " and ".join(missing),
                )

        application = (
            Application.builder()
            .token(BOT_TOKEN)
            .concurrent_updates(True)
            .post_init(post_init)
            .post_shutdown(post_shutdown)
            .build()
        )

        # Register user commands (pass db via partial)
        application.add_handler(CommandHandler("start", partial(start_command, db=db)))
        application.add_handler(CommandHandler("about", partial(about_command, db=db)))
        application.add_handler(CommandHandler("help", partial(help_command, db=db)))
        application.add_handler(CommandHandler("balance", partial(balance_command, db=db)))
        application.add_handler(CommandHandler("qd", partial(checkin_command, db=db)))
        application.add_handler(CommandHandler("invite", partial(invite_command, db=db)))
        application.add_handler(CommandHandler("use", partial(use_command, db=db)))
        application.add_handler(CommandHandler("history", partial(history_command, db=db)))

        # Register verification commands
        application.add_handler(CommandHandler("verify", partial(verify_command, db=db)))
        application.add_handler(CommandHandler("verify2", partial(verify2_command, db=db)))
        application.add_handler(CommandHandler("verify3", partial(verify3_command, db=db)))
        application.add_handler(CommandHandler("verify4", partial(verify4_command, db=db)))
        application.add_handler(CommandHandler("verify5", partial(verify5_command, db=db)))
        application.add_handler(CommandHandler("verify6", partial(verify6_command, db=db)))
        application.add_handler(CommandHandler("getV4Code", partial(getV4Code_command, db=db)))
        application.add_handler(CommandHandler("check", partial(check_command, db=db)))

        # Register admin commands
        application.add_handler(CommandHandler("addbalance", partial(addbalance_command, db=db)))
        application.add_handler(CommandHandler("block", partial(block_command, db=db)))
        application.add_handler(CommandHandler("white", partial(white_command, db=db)))
        application.add_handler(CommandHandler("blacklist", partial(blacklist_command, db=db)))
        application.add_handler(CommandHandler("genkey", partial(genkey_command, db=db)))
        application.add_handler(CommandHandler("listkeys", partial(listkeys_command, db=db)))
        application.add_handler(CommandHandler("broadcast", partial(broadcast_command, db=db)))
        application.add_handler(CommandHandler("programs", partial(programs_command, db=db)))
        application.add_handler(CommandHandler("health", partial(health_command, db=db)))
        application.add_handler(CommandHandler("setprogram", partial(setprogram_command, db=db)))
        application.add_handler(CommandHandler("resetprogram", partial(resetprogram_command, db=db)))

        # Register error handler
        application.add_error_handler(error_handler)

        # Graceful shutdown on SIGTERM / SIGINT
        loop = asyncio.get_running_loop()
        stop_event = asyncio.Event()

        def _request_stop():
            stop_event.set()

        for sig in (signal.SIGINT, signal.SIGTERM):
            try:
                loop.add_signal_handler(sig, _request_stop)
            except NotImplementedError:
                pass

        await application.initialize()
        await application.start()
        await application.updater.start_polling(drop_pending_updates=True)
        logger.info("Bot is running. Waiting for stop signal...")
        await stop_event.wait()
        await application.updater.stop()
        await application.stop()
        await application.shutdown()
        logger.info("Bot stopped gracefully.")

    except Exception as e:
        logger.error("Fatal error during bot operation: %s", e)
        raise
    finally:
        if db:
            db.close_pool()
            logger.info("Database connection pool closed.")
        reset_solver_cache()


def main():
    """Main entry point (sync wrapper for backwards compatibility)."""
    asyncio.run(_async_main())


if __name__ == "__main__":
    main()
