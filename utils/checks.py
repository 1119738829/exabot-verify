"""Permission and Chat Type Checks"""
import logging
from telegram import Update
from telegram.error import TelegramError
from telegram.ext import ContextTypes

from config import CHANNEL_USERNAME

logger = logging.getLogger(__name__)


def is_group_chat(update: Update) -> bool:
    """Return True if the update comes from a group or supergroup."""
    chat = update.effective_chat
    return bool(chat and chat.type in ("group", "supergroup"))


async def reject_group_command(update: Update) -> bool:
    """Restrict group chats to /verify, /verify2, /verify3, /verify4, /verify5, and /qd."""
    if is_group_chat(update):
        await update.message.reply_text(
            "Group chats only support /verify /verify2 /verify3 /verify4 /verify5 /qd. "
            "Please use other commands in a private chat."
        )
        return True
    return False


async def check_channel_membership(user_id: int, context: ContextTypes.DEFAULT_TYPE) -> bool:
    """Return True if the user is a member of the configured channel."""
    try:
        member = await context.bot.get_chat_member(f"@{CHANNEL_USERNAME}", user_id)
        return member.status in ["member", "administrator", "creator"]
    except TelegramError as e:
        logger.error("Failed to check channel membership: %s", e)
        return False
