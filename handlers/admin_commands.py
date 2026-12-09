"""Admin Command Handlers"""
import asyncio
import logging
from datetime import datetime

from telegram import Update
from telegram.error import TelegramError
from telegram.ext import ContextTypes

from config import ADMIN_USER_ID
from database_mysql import Database
from utils import payments
from utils import platforms
from utils.checks import reject_group_command
from utils.concurrency import get_concurrency_stats

logger = logging.getLogger(__name__)


def _format_programs_status() -> str:
    """Build the /programs status message."""
    lines = ["🧩 Platform status", ""]
    for info in platforms.describe_platforms():
        if info.get("disabled"):
            lines.append(
                f"⛔ {info['command']} - {info['name']}\n"
                f"   closed: {info.get('closed_note') or 'offer closed'}"
            )
            continue
        marker = "✅" if info["valid_program_id"] else "⚠️"
        lines.append(
            f"{marker} {info['command']} - {info['name']}\n"
            f"   programId: {info['program_id'] or '(missing)'} "
            f"[{info['program_id_source']}]\n"
            f"   captcha: {info['captcha_service']} | "
            f"api key: {'set' if info['captcha_api_key_set'] else 'missing'} | "
            f"sitekey: {'set' if info['captcha_sitekey_set'] else 'missing'} | "
            f"type: {info.get('captcha_task_type', 'auto')} | "
            f"ready: {'yes' if info.get('captcha_ready') else 'no'}"
        )
    lines.append("")
    lines.append(
        "Program IDs can be changed with:\n"
        "/setprogram <platform> <program_id>\n"
        "/resetprogram <platform>"
    )
    return "\n".join(lines)


async def health_command(update: Update, context: ContextTypes.DEFAULT_TYPE, db: Database):
    """Handle /health - show database, CAPTCHA and concurrency status."""
    if await reject_group_command(update):
        return

    if update.effective_user.id != ADMIN_USER_ID:
        await update.message.reply_text("You are not authorized to use this command.")
        return

    db_status = "✅ reachable"
    try:
        db.get_user(update.effective_user.id)
    except Exception as e:
        db_status = f"❌ unreachable ({e})"

    services = sorted(
        {
            platforms.get_captcha_service(p.key)
            for p in platforms.all_platforms()
            if platforms.get_captcha_service(p.key)
        }
    )
    captcha_status = (
        ", ".join(services) if services else "(disabled - manual tokens required)"
    )

    try:
        payment_status = payments.describe_payment_status(db=db)
        pending_orders = db.get_payment_stats().get(payments.STATUS_PENDING, {}).get("count", 0)
        stars = payment_status["stars"]
        payment_line = (
            f"Payments: {payment_status['provider']} ({'ready' if payment_status['ready'] else 'not ready'}) | "
            f"charge currency: {payment_status['charge_currency']} | "
            f"packages: {len(payment_status['packages'])} [{payment_status['packages_source']}] | "
            f"pending orders: {pending_orders}\n"
            f"Telegram Stars: "
            f"{'enabled' if stars['enabled'] else 'not active'} "
            f"({stars['currency']}, no provider token required)"
        )
    except Exception as e:
        payment_line = f"Payments: unavailable ({e})"

    try:
        stats = get_concurrency_stats()
        concurrency_lines = [
            f"   {vtype}: {info['in_use']}/{info['limit']} in use"
            for vtype, info in sorted(stats.items())
        ]
        concurrency_text = "\n".join(concurrency_lines) or "   (idle)"
    except Exception as e:
        concurrency_text = f"   unavailable ({e})"

    await update.message.reply_text(
        "🩺 Bot health\n\n"
        f"Database: {db_status}\n"
        f"CAPTCHA services: {captcha_status}\n"
        f"{payment_line}\n"
        "Concurrency:\n"
        f"{concurrency_text}"
    )


async def programs_command(update: Update, context: ContextTypes.DEFAULT_TYPE, db: Database):
    """Handle /programs - show program IDs and CAPTCHA configuration."""
    if await reject_group_command(update):
        return

    if update.effective_user.id != ADMIN_USER_ID:
        await update.message.reply_text("You are not authorized to use this command.")
        return

    await update.message.reply_text(_format_programs_status())


async def setprogram_command(update: Update, context: ContextTypes.DEFAULT_TYPE, db: Database):
    """Handle /setprogram - update a platform program ID at runtime."""
    if await reject_group_command(update):
        return

    if update.effective_user.id != ADMIN_USER_ID:
        await update.message.reply_text("You are not authorized to use this command.")
        return

    if not context.args or len(context.args) < 2:
        await update.message.reply_text(
            "Usage: /setprogram <platform> <program_id>\n\n"
            "Platforms: one, k12, spotify, bolt, youtube, military\n"
            "Example: /setprogram spotify 63fd266996552d469aea40e1"
        )
        return

    platform = platforms.get_platform(context.args[0])
    if not platform:
        await update.message.reply_text(
            f"Unknown platform '{context.args[0]}'. "
            "Valid platforms: one, k12, spotify, bolt, youtube, military"
        )
        return

    program_id = context.args[1].strip()
    if not platforms.is_valid_program_id(program_id):
        await update.message.reply_text(
            "❌ Invalid program ID.\n"
            "It must be a 24 character hexadecimal string "
            "(for example 63fd266996552d469aea40e1)."
        )
        return

    if not db.set_setting(platforms.program_setting_key(platform), program_id):
        await update.message.reply_text("❌ Failed to store the program ID. Please try again.")
        return

    platforms.set_program_override(platform.key, program_id)

    await update.message.reply_text(
        f"✅ Program ID updated for {platform.name} ({platform.command})\n"
        f"   {program_id}\n"
        "The new ID is active immediately - no restart required."
    )


async def resetprogram_command(update: Update, context: ContextTypes.DEFAULT_TYPE, db: Database):
    """Handle /resetprogram - drop a runtime program ID override."""
    if await reject_group_command(update):
        return

    if update.effective_user.id != ADMIN_USER_ID:
        await update.message.reply_text("You are not authorized to use this command.")
        return

    if not context.args:
        await update.message.reply_text(
            "Usage: /resetprogram <platform>\n\n"
            "Platforms: one, k12, spotify, bolt, youtube, military"
        )
        return

    platform = platforms.get_platform(context.args[0])
    if not platform:
        await update.message.reply_text(
            f"Unknown platform '{context.args[0]}'. "
            "Valid platforms: one, k12, spotify, bolt, youtube, military"
        )
        return

    db.delete_setting(platforms.program_setting_key(platform))
    platforms.clear_program_override(platform.key)

    program_id, source = platforms.resolve_program_id(platform.key)
    await update.message.reply_text(
        f"✅ Runtime override removed for {platform.name} ({platform.command}).\n"
        f"   Active program ID: {program_id or '(missing)'} [{source}]"
    )


async def cleanhistory_command(update: Update, context: ContextTypes.DEFAULT_TYPE, db: Database):
    """Handle /cleanhistory - delete old verification records."""
    if await reject_group_command(update):
        return

    if update.effective_user.id != ADMIN_USER_ID:
        await update.message.reply_text("You are not authorized to use this command.")
        return

    raw = context.args[0].strip().lower() if context.args else "30"
    if raw in ("all", "0"):
        days = 0
    else:
        try:
            days = int(raw)
        except ValueError:
            days = -1
        if days < 1 or days > 3650:
            await update.message.reply_text(
                "Usage: /cleanhistory [days|all]\n\n"
                "/cleanhistory 30 - delete records older than 30 days\n"
                "/cleanhistory all - delete every verification record"
            )
            return

    deleted = db.delete_old_verifications(days)
    if deleted is None:
        await update.message.reply_text(
            "❌ Failed to delete the records. Check the server log."
        )
        return

    scope = "every verification record" if days == 0 else f"records older than {days} day(s)"
    await update.message.reply_text(f"🧹 Deleted {deleted} {scope}.")


async def addbalance_command(update: Update, context: ContextTypes.DEFAULT_TYPE, db: Database):
    """Handle /addbalance - add credits to a user."""
    if await reject_group_command(update):
        return

    user_id = update.effective_user.id

    if user_id != ADMIN_USER_ID:
        await update.message.reply_text("You are not authorized to use this command.")
        return

    if not context.args or len(context.args) < 2:
        await update.message.reply_text(
            "Usage: /addbalance <user_id> <amount>\n\nExample: /addbalance 123456789 10"
        )
        return

    try:
        target_user_id = int(context.args[0])
        amount = int(context.args[1])

        if amount <= 0:
            await update.message.reply_text("Credit amount must be greater than 0.")
            return

        if not db.user_exists(target_user_id):
            await update.message.reply_text("User not found.")
            return

        if db.add_balance(target_user_id, amount):
            user = db.get_user(target_user_id)
            await update.message.reply_text(
                f"✅ Added {amount} credit(s) to user {target_user_id}.\n"
                f"Current balance: {user['balance']}"
            )
        else:
            await update.message.reply_text("Operation failed. Please try again later.")
    except ValueError:
        await update.message.reply_text("Invalid arguments. Please enter valid integers.")


async def block_command(update: Update, context: ContextTypes.DEFAULT_TYPE, db: Database):
    """Handle /block - block a user."""
    if await reject_group_command(update):
        return

    user_id = update.effective_user.id

    if user_id != ADMIN_USER_ID:
        await update.message.reply_text("You are not authorized to use this command.")
        return

    if not context.args:
        await update.message.reply_text(
            "Usage: /block <user_id>\n\nExample: /block 123456789"
        )
        return

    try:
        target_user_id = int(context.args[0])

        if not db.user_exists(target_user_id):
            await update.message.reply_text("User not found.")
            return

        if db.block_user(target_user_id):
            await update.message.reply_text(f"✅ User {target_user_id} has been blocked.")
        else:
            await update.message.reply_text("Operation failed. Please try again later.")
    except ValueError:
        await update.message.reply_text("Invalid argument. Please enter a valid user ID.")


async def white_command(update: Update, context: ContextTypes.DEFAULT_TYPE, db: Database):
    """Handle /white - unblock a user."""
    if await reject_group_command(update):
        return

    user_id = update.effective_user.id

    if user_id != ADMIN_USER_ID:
        await update.message.reply_text("You are not authorized to use this command.")
        return

    if not context.args:
        await update.message.reply_text(
            "Usage: /white <user_id>\n\nExample: /white 123456789"
        )
        return

    try:
        target_user_id = int(context.args[0])

        if not db.user_exists(target_user_id):
            await update.message.reply_text("User not found.")
            return

        if db.unblock_user(target_user_id):
            await update.message.reply_text(f"✅ User {target_user_id} has been unblocked.")
        else:
            await update.message.reply_text("Operation failed. Please try again later.")
    except ValueError:
        await update.message.reply_text("Invalid argument. Please enter a valid user ID.")


async def blacklist_command(update: Update, context: ContextTypes.DEFAULT_TYPE, db: Database):
    """Handle /blacklist - view blocked users."""
    if await reject_group_command(update):
        return

    user_id = update.effective_user.id

    if user_id != ADMIN_USER_ID:
        await update.message.reply_text("You are not authorized to use this command.")
        return

    blacklist = db.get_blacklist()

    if not blacklist:
        await update.message.reply_text("The blacklist is empty.")
        return

    msg = "📋 Blacklist:\n\n"
    for user in blacklist:
        entry = (
            f"User ID: {user['user_id']}\n"
            f"Username: @{user['username']}\n"
            f"Name: {user['full_name']}\n"
            "---\n"
        )
        if len(msg) + len(entry) > 4000:
            await update.message.reply_text(msg)
            msg = ""
        msg += entry

    if msg:
        await update.message.reply_text(msg)


async def genkey_command(update: Update, context: ContextTypes.DEFAULT_TYPE, db: Database):
    """Handle /genkey - generate a redeem key."""
    if await reject_group_command(update):
        return

    user_id = update.effective_user.id

    if user_id != ADMIN_USER_ID:
        await update.message.reply_text("You are not authorized to use this command.")
        return

    if not context.args or len(context.args) < 2:
        await update.message.reply_text(
            "Usage: /genkey <key_code> <credits> [max_uses] [expire_days]\n\n"
            "Examples:\n"
            "/genkey starter20 20 - 20 credits (single use, never expires)\n"
            "/genkey vip100 50 10 - 50 credits (10 uses, never expires)\n"
            "/genkey temp30 30 1 7 - 30 credits (single use, expires in 7 days)"
        )
        return

    try:
        key_code = context.args[0].strip()
        balance = int(context.args[1])
        max_uses = int(context.args[2]) if len(context.args) > 2 else 1
        expire_days = int(context.args[3]) if len(context.args) > 3 else None

        if balance <= 0:
            await update.message.reply_text("Credit amount must be greater than 0.")
            return

        if max_uses <= 0:
            await update.message.reply_text("Max uses must be greater than 0.")
            return

        if db.create_card_key(key_code, balance, user_id, max_uses, expire_days):
            msg = (
                "✅ Redeem key created!\n\n"
                f"Key: {key_code}\n"
                f"Credits: {balance}\n"
                f"Max uses: {max_uses}\n"
            )
            if expire_days:
                msg += f"Expires in: {expire_days} day(s)\n"
            else:
                msg += "Expires: Never\n"
            msg += f"\nRedeem with: /use {key_code}"
            await update.message.reply_text(msg)
        else:
            await update.message.reply_text("Key already exists or creation failed.")
    except ValueError:
        await update.message.reply_text("Invalid arguments. Please enter valid integers.")


async def listkeys_command(update: Update, context: ContextTypes.DEFAULT_TYPE, db: Database):
    """Handle /listkeys - list redeem keys."""
    if await reject_group_command(update):
        return

    user_id = update.effective_user.id

    if user_id != ADMIN_USER_ID:
        await update.message.reply_text("You are not authorized to use this command.")
        return

    keys = db.get_all_card_keys()

    if not keys:
        await update.message.reply_text("No redeem keys found.")
        return

    msg = "📋 Redeem Keys:\n\n"
    for key in keys[:20]:
        msg += f"Key: {key['key_code']}\n"
        msg += f"Credits: {key['balance']}\n"
        msg += f"Uses: {key['current_uses']}/{key['max_uses']}\n"

        if key["expire_at"]:
            raw_expire = key["expire_at"]
            expire_time = (
                raw_expire
                if isinstance(raw_expire, datetime)
                else datetime.fromisoformat(raw_expire)
            )
            if datetime.now() > expire_time:
                msg += "Status: Expired\n"
            else:
                days_left = (expire_time - datetime.now()).days
                msg += f"Status: Active ({days_left} day(s) left)\n"
        else:
            msg += "Status: Permanent\n"

        msg += "---\n"

    if len(keys) > 20:
        msg += f"\n(Showing first 20 of {len(keys)} keys)"

    await update.message.reply_text(msg)


async def broadcast_command(update: Update, context: ContextTypes.DEFAULT_TYPE, db: Database):
    """Handle /broadcast - broadcast a message to all users."""
    if await reject_group_command(update):
        return

    user_id = update.effective_user.id
    if user_id != ADMIN_USER_ID:
        await update.message.reply_text("You are not authorized to use this command.")
        return

    text = " ".join(context.args).strip() if context.args else ""
    if not text and update.message.reply_to_message:
        text = update.message.reply_to_message.text or ""

    if not text:
        await update.message.reply_text(
            "Usage: /broadcast <text>, or reply to a message with /broadcast"
        )
        return

    user_ids = db.get_all_user_ids()
    success, failed = 0, 0

    status_msg = await update.message.reply_text(
        f"📢 Starting broadcast to {len(user_ids)} user(s)..."
    )

    # Send in batches of 20 with a short delay between batches to respect Telegram limits
    BATCH_SIZE = 20
    BATCH_DELAY = 1.0

    for i in range(0, len(user_ids), BATCH_SIZE):
        batch = user_ids[i : i + BATCH_SIZE]

        async def _send(uid: int) -> bool:
            try:
                await context.bot.send_message(chat_id=uid, text=text)
                return True
            except Exception as e:
                logger.warning("Broadcast to %s failed: %s", uid, e)
                return False

        results = await asyncio.gather(*[_send(uid) for uid in batch])
        success += sum(1 for r in results if r)
        failed += sum(1 for r in results if not r)

        if i + BATCH_SIZE < len(user_ids):
            await asyncio.sleep(BATCH_DELAY)

    try:
        await status_msg.edit_text(
            f"✅ Broadcast complete!\nSucceeded: {success}\nFailed: {failed}"
        )
    except TelegramError as e:
        # Never let a status-message edit failure mask the broadcast result
        logger.warning("Failed to edit broadcast status message: %s", e)
        await update.message.reply_text(
            f"✅ Broadcast complete!\nSucceeded: {success}\nFailed: {failed}"
        )
