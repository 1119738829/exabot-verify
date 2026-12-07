"""Verification Command Handlers"""
import asyncio
import logging
import time
from typing import Callable, Optional

import httpx
from telegram import Update
from telegram.error import TelegramError
from telegram.ext import ContextTypes

from Boltnew.sheerid_verifier import SheerIDVerifier as BoltnewVerifier
from config import VERIFY_COST
from database_mysql import Database
from k12.sheerid_verifier import SheerIDVerifier as K12Verifier
from one.sheerid_verifier import SheerIDVerifier as OneVerifier
from spotify.sheerid_verifier import SheerIDVerifier as SpotifyVerifier
from utils.checks import reject_group_command
from utils.messages import get_insufficient_balance_message, get_verify_usage_message
from youtube.sheerid_verifier import SheerIDVerifier as YouTubeVerifier

try:
    from utils.concurrency import get_verification_semaphore
except ImportError:
    def get_verification_semaphore(verification_type: str):
        return asyncio.Semaphore(3)

logger = logging.getLogger(__name__)


async def _safe_edit_text(
    message, text: str, parse_mode: Optional[str] = None
) -> None:
    """Safely edit a status message so TelegramError does not trigger a false refund."""
    try:
        await message.edit_text(text, parse_mode=parse_mode)
    except TelegramError:
        pass


async def _handle_standard_verification(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
    db: Database,
    verifier_class,
    command_name: str,
    semaphore_key: str,
    service_name: str,
    parse_func: Callable[[str], Optional[str]],
    start_message: str,
    success_header: str,
    pending_text: str,
    redirect_prefix: str,
    error_log_prefix: str,
) -> None:
    """Shared verification flow preserving all original messages and behavior."""
    user_id = update.effective_user.id

    if db.is_user_blocked(user_id):
        await update.message.reply_text("You are blocked and cannot use this feature.")
        return

    if not db.user_exists(user_id):
        await update.message.reply_text("Please register first using /start.")
        return

    if not context.args:
        await update.message.reply_text(
            get_verify_usage_message(command_name, service_name)
        )
        return

    url = context.args[0]
    user = db.get_user(user_id)
    if user["balance"] < VERIFY_COST:
        await update.message.reply_text(
            get_insufficient_balance_message(user["balance"])
        )
        return

    verification_id = parse_func(url)
    if not verification_id:
        await update.message.reply_text("Invalid SheerID URL. Please check and try again.")
        return

    if not db.deduct_balance(user_id, VERIFY_COST):
        await update.message.reply_text("Failed to deduct credits. Please try again later.")
        return

    processing_msg = await update.message.reply_text(
        start_message.format(verification_id=verification_id, cost=VERIFY_COST)
    )

    semaphore = get_verification_semaphore(semaphore_key)

    try:
        async with semaphore:
            verifier = verifier_class(verification_id)
            result = await asyncio.to_thread(verifier.verify)

        db.add_verification(
            user_id,
            semaphore_key,
            url,
            "success" if result["success"] else "failed",
            str(result),
        )

        if result["success"]:
            result_msg = success_header
            if result.get("pending"):
                result_msg += pending_text
            if result.get("redirect_url"):
                result_msg += f"{redirect_prefix}{result['redirect_url']}"
            await _safe_edit_text(processing_msg, result_msg)
        else:
            db.add_balance(user_id, VERIFY_COST)
            await _safe_edit_text(
                processing_msg,
                f"❌ Verification failed: {result.get('message', 'Unknown error')}\n\n"
                f"Refunded {VERIFY_COST} credit(s)",
            )
    except Exception as e:
        logger.error("%s: %s", error_log_prefix, e)
        db.add_balance(user_id, VERIFY_COST)
        await _safe_edit_text(
            processing_msg,
            f"❌ An error occurred during processing: {str(e)}\n\n"
            f"Refunded {VERIFY_COST} credit(s)",
        )


async def verify_command(update: Update, context: ContextTypes.DEFAULT_TYPE, db: Database):
    """Handle /verify command - Gemini One Pro."""
    await _handle_standard_verification(
        update=update,
        context=context,
        db=db,
        verifier_class=OneVerifier,
        command_name="/verify",
        semaphore_key="gemini_one_pro",
        service_name="Gemini One Pro",
        parse_func=OneVerifier.parse_verification_id,
        start_message=(
            "Starting Gemini One Pro verification...\n"
            "Verification ID: {verification_id}\n"
            "Deducted {cost} credit(s)\n\n"
            "Please wait, this may take 1-2 minutes..."
        ),
        success_header="✅ Verification submitted successfully!\n\n",
        pending_text="Document submitted, awaiting review.\n",
        redirect_prefix="Redirect URL:\n",
        error_log_prefix="Verification error",
    )


async def verify2_command(update: Update, context: ContextTypes.DEFAULT_TYPE, db: Database):
    """Handle /verify2 command - ChatGPT Teacher K12."""
    await _handle_standard_verification(
        update=update,
        context=context,
        db=db,
        verifier_class=K12Verifier,
        command_name="/verify2",
        semaphore_key="chatgpt_teacher_k12",
        service_name="ChatGPT Teacher K12",
        parse_func=K12Verifier.parse_verification_id,
        start_message=(
            "Starting ChatGPT Teacher K12 verification...\n"
            "Verification ID: {verification_id}\n"
            "Deducted {cost} credit(s)\n\n"
            "Please wait, this may take 1-2 minutes..."
        ),
        success_header="✅ Verification submitted successfully!\n\n",
        pending_text="Document submitted, awaiting review.\n",
        redirect_prefix="Redirect URL:\n",
        error_log_prefix="Verification error",
    )


async def verify3_command(update: Update, context: ContextTypes.DEFAULT_TYPE, db: Database):
    """Handle /verify3 command - Spotify Student."""
    await _handle_standard_verification(
        update=update,
        context=context,
        db=db,
        verifier_class=SpotifyVerifier,
        command_name="/verify3",
        semaphore_key="spotify_student",
        service_name="Spotify Student",
        parse_func=SpotifyVerifier.parse_verification_id,
        start_message=(
            "🎵 Starting Spotify Student verification...\n"
            "Deducted {cost} credit(s)\n\n"
            "📝 Generating student profile...\n"
            "🎨 Generating student ID PNG...\n"
            "📤 Submitting document..."
        ),
        success_header="✅ Spotify Student verification submitted!\n\n",
        pending_text=(
            "✨ Document submitted, awaiting SheerID review\n"
            "⏱️ Estimated review time: a few minutes\n\n"
        ),
        redirect_prefix="🔗 Redirect URL:\n",
        error_log_prefix="Spotify verification error",
    )


async def verify4_command(update: Update, context: ContextTypes.DEFAULT_TYPE, db: Database):
    """Handle /verify4 command - Bolt.new Teacher."""
    user_id = update.effective_user.id

    if db.is_user_blocked(user_id):
        await update.message.reply_text("You are blocked and cannot use this feature.")
        return

    if not db.user_exists(user_id):
        await update.message.reply_text("Please register first using /start.")
        return

    if not context.args:
        await update.message.reply_text(
            get_verify_usage_message("/verify4", "Bolt.new Teacher")
        )
        return

    url = context.args[0]
    user = db.get_user(user_id)
    if user["balance"] < VERIFY_COST:
        await update.message.reply_text(
            get_insufficient_balance_message(user["balance"])
        )
        return

    external_user_id = BoltnewVerifier.parse_external_user_id(url)
    verification_id = BoltnewVerifier.parse_verification_id(url)

    if not external_user_id and not verification_id:
        await update.message.reply_text("Invalid SheerID URL. Please check and try again.")
        return

    if not db.deduct_balance(user_id, VERIFY_COST):
        await update.message.reply_text("Failed to deduct credits. Please try again later.")
        return

    processing_msg = await update.message.reply_text(
        f"🚀 Starting Bolt.new Teacher verification...\n"
        f"Deducted {VERIFY_COST} credit(s)\n\n"
        "📤 Submitting document..."
    )

    semaphore = get_verification_semaphore("bolt_teacher")

    try:
        async with semaphore:
            verifier = BoltnewVerifier(url, verification_id=verification_id)
            result = await asyncio.to_thread(verifier.verify)

        if not result.get("success"):
            db.add_balance(user_id, VERIFY_COST)
            await _safe_edit_text(
                processing_msg,
                f"❌ Document submission failed: {result.get('message', 'Unknown error')}\n\n"
                f"Refunded {VERIFY_COST} credit(s)",
            )
            return

        vid = result.get("verification_id", "")
        if not vid:
            db.add_balance(user_id, VERIFY_COST)
            await _safe_edit_text(
                processing_msg,
                f"❌ Failed to obtain verification ID\n\n"
                f"Refunded {VERIFY_COST} credit(s)",
            )
            return

        await _safe_edit_text(
            processing_msg,
            f"✅ Document submitted!\n"
            f"📋 Verification ID: `{vid}`\n\n"
            f"🔍 Polling for reward code...\n"
            f"(Waiting up to 20 seconds)",
            parse_mode="Markdown",
        )

        code = await _auto_get_reward_code(vid, max_wait=20, interval=5)

        if code:
            result_msg = (
                f"🎉 Verification succeeded!\n\n"
                f"✅ Document submitted\n"
                f"✅ Review approved\n"
                f"✅ Code retrieved\n\n"
                f"🎁 Code: `{code}`\n"
            )
            if result.get("redirect_url"):
                result_msg += f"\n🔗 Redirect URL:\n{result['redirect_url']}"

            await _safe_edit_text(processing_msg, result_msg, parse_mode="Markdown")

            db.add_verification(
                user_id,
                "bolt_teacher",
                url,
                "success",
                f"Code: {code}",
                vid,
            )
        else:
            await _safe_edit_text(
                processing_msg,
                f"✅ Document submitted successfully!\n\n"
                f"⏳ The code is not ready yet (review typically takes 1-5 minutes)\n\n"
                f"📋 Verification ID: `{vid}`\n\n"
                f"💡 Check status later with:\n"
                f"`/getV4Code {vid}`\n\n"
                f"Note: Credits have already been consumed; checking status is free.",
                parse_mode="Markdown",
            )

            db.add_verification(
                user_id,
                "bolt_teacher",
                url,
                "pending",
                "Waiting for review",
                vid,
            )

    except Exception as e:
        logger.error("Bolt.new verification error: %s", e)
        db.add_balance(user_id, VERIFY_COST)
        await _safe_edit_text(
            processing_msg,
            f"❌ An error occurred during processing: {str(e)}\n\n"
            f"Refunded {VERIFY_COST} credit(s)",
        )


async def _auto_get_reward_code(
    verification_id: str,
    max_wait: int = 20,
    interval: int = 5,
) -> Optional[str]:
    """Poll SheerID verification status briefly for a reward code."""
    start_time = time.time()

    async with httpx.AsyncClient(timeout=30.0) as client:
        while True:
            elapsed = int(time.time() - start_time)

            if elapsed >= max_wait:
                logger.info("Auto code polling timed out (%ss); user can query manually", elapsed)
                return None

            try:
                response = await client.get(
                    f"https://my.sheerid.com/rest/v2/verification/{verification_id}"
                )

                if response.status_code == 200:
                    data = response.json()
                    current_step = data.get("currentStep")

                    if current_step == "success":
                        code = data.get("rewardCode") or (data.get("rewardData") or {}).get("rewardCode")
                        if code:
                            logger.info("Retrieved reward code %s in %ss", code, elapsed)
                            return code
                    elif current_step == "error":
                        logger.warning("Review failed: %s", data.get("errorIds", []))
                        return None

                await asyncio.sleep(interval)

            except Exception as e:
                logger.warning("Error polling reward code: %s", e)
                await asyncio.sleep(interval)


async def verify5_command(update: Update, context: ContextTypes.DEFAULT_TYPE, db: Database):
    """Handle /verify5 command - YouTube Student Premium."""
    await _handle_standard_verification(
        update=update,
        context=context,
        db=db,
        verifier_class=YouTubeVerifier,
        command_name="/verify5",
        semaphore_key="youtube_student",
        service_name="YouTube Student Premium",
        parse_func=YouTubeVerifier.parse_verification_id,
        start_message=(
            "📺 Starting YouTube Student Premium verification...\n"
            "Deducted {cost} credit(s)\n\n"
            "📝 Generating student profile...\n"
            "🎨 Generating student ID PNG...\n"
            "📤 Submitting document..."
        ),
        success_header="✅ YouTube Student Premium verification submitted!\n\n",
        pending_text=(
            "✨ Document submitted, awaiting SheerID review\n"
            "⏱️ Estimated review time: a few minutes\n\n"
        ),
        redirect_prefix="🔗 Redirect URL:\n",
        error_log_prefix="YouTube verification error",
    )


async def getV4Code_command(update: Update, context: ContextTypes.DEFAULT_TYPE, db: Database):
    """Handle /getV4Code command - fetch Bolt.new Teacher reward code."""
    if await reject_group_command(update):
        return

    user_id = update.effective_user.id

    if db.is_user_blocked(user_id):
        await update.message.reply_text("You are blocked and cannot use this feature.")
        return

    if not db.user_exists(user_id):
        await update.message.reply_text("Please register first using /start.")
        return

    if not context.args:
        await update.message.reply_text(
            "Usage: /getV4Code <verification_id>\n\n"
            "Example: /getV4Code 6929436b50d7dc18638890d0\n\n"
            "The verification_id is returned by /verify4."
        )
        return

    verification_id = context.args[0].strip()

    processing_msg = await update.message.reply_text(
        "🔍 Querying verification code, please wait..."
    )

    try:
        async with httpx.AsyncClient(timeout=30.0) as client:
            response = await client.get(
                f"https://my.sheerid.com/rest/v2/verification/{verification_id}"
            )

            if response.status_code != 200:
                await _safe_edit_text(
                    processing_msg,
                    f"❌ Query failed, status code: {response.status_code}\n\n"
                    "Please try again later or contact an admin.",
                )
                return

            data = response.json()
            current_step = data.get("currentStep")
            reward_code = data.get("rewardCode") or (data.get("rewardData") or {}).get("rewardCode")
            redirect_url = data.get("redirectUrl")

            if current_step == "success" and reward_code:
                result_msg = "✅ Verification succeeded!\n\n"
                result_msg += f"🎉 Code: `{reward_code}`\n\n"
                if redirect_url:
                    result_msg += f"Redirect URL:\n{redirect_url}"
                await _safe_edit_text(processing_msg, result_msg, parse_mode="Markdown")
            elif current_step == "pending":
                await _safe_edit_text(
                    processing_msg,
                    "⏳ Verification is still under review. Please try again later.\n\n"
                    "This usually takes 1-5 minutes.",
                )
            elif current_step == "error":
                error_ids = data.get("errorIds", [])
                await _safe_edit_text(
                    processing_msg,
                    f"❌ Verification failed\n\n"
                    f"Errors: {', '.join(error_ids) if error_ids else 'Unknown error'}",
                )
            else:
                await _safe_edit_text(
                    processing_msg,
                    f"⚠️ Current status: {current_step}\n\n"
                    "Code has not been generated yet. Please try again later.",
                )

    except Exception as e:
        logger.error("Failed to fetch Bolt.new verification code: %s", e)
        await _safe_edit_text(
            processing_msg,
            f"❌ An error occurred while querying: {str(e)}\n\n"
            "Please try again later or contact an admin.",
        )
