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
from military.sheerid_verifier import SheerIDVerifier as MilitaryVerifier
from one.sheerid_verifier import SheerIDVerifier as OneVerifier
from spotify.sheerid_verifier import SheerIDVerifier as SpotifyVerifier
from utils import platforms
from utils.checks import reject_group_command
from utils.sheerid_base import BaseSheerIDVerifier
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


def _captcha_failure_message(result: dict, command_name: str) -> str:
    """Build user guidance that separates solver output from SheerID validation."""
    captcha_state = result.get("captcha_state") or {}
    solver_note = ""
    if captcha_state.get("solver_last_status") == "solved":
        solver_note = (
            "The automatic solver returned a token, but SheerID rejected it. "
            "This is a SheerID-side rejection, not a solver timeout. Check the "
            "CAPTCHA type/site key and the page URL; a manual token may also be "
            "tried.\n\n"
        )
    elif captcha_state.get("token_source") == "manual":
        solver_note = (
            "SheerID rejected the manual token. Make sure it was copied from the "
            "same verification session and has not expired.\n\n"
        )
    return (
        f"❌ Verification failed: SheerID rejected the CAPTCHA token\n\n"
        f"{solver_note}"
        f"SheerID requires a valid CAPTCHA token (hCaptcha / Turnstile) for "
        f"step 2.\n\n"
        f"📋 How to get the token:\n"
        f"1. Open the verification page in your browser\n"
        f"2. Open DevTools (F12) → Network tab\n"
        f"3. Solve the CAPTCHA challenge manually\n"
        f"4. Find the request to sheerid.com and look for 'captchaToken' in the "
        f"request body\n"
        f"5. Copy the token value\n\n"
        f"💡 Then retry with:\n"
        f"`{command_name} <verification_url> <captcha_token>`\n\n"
        f"Refunded {VERIFY_COST} credit(s)"
    )


def _captcha_problem(result: dict) -> bool:
    """Return True when the result describes a SheerID CAPTCHA rejection."""
    error_msg = result.get("message", "")
    return bool(
        result.get("captcha_rejected")
        or "invalidCaptchaToken" in error_msg
        or "captcha" in error_msg.lower()
    )


async def _handle_standard_verification(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
    db: Database,
    verifier_class,
    command_name: str,
    verification_type: str,
    service_name: str,
    parse_func: Callable[[str], Optional[str]],
):
    """Shared verification flow for /verify, /verify2, /verify3, /verify5, /verify6."""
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
    captcha_token = context.args[1] if len(context.args) > 1 else None
    user = db.get_user(user_id)
    if not user:
        await update.message.reply_text("Please register first using /start.")
        return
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
        f"Starting {service_name} verification...\n"
        f"Verification ID: {verification_id}\n"
        f"Deducted {VERIFY_COST} credit(s)\n\n"
        "Please wait, this may take 1-2 minutes..."
    )

    # Proactive CAPTCHA info message
    if not captcha_token:
        platform = platforms.platform_for_verification_type(verification_type)
        platform_key = platform.key if platform else None
        if platforms.is_captcha_ready(platform_key):
            service = platforms.get_captcha_service(platform_key)
            await update.message.reply_text(
                "🔐 **CAPTCHA Notice:**\n"
                "SheerID requires a CAPTCHA token (hCaptcha/Turnstile) for verification.\n\n"
                f"🤖 **Automatic solving is enabled** ({service}).\n"
                "The bot solves the CAPTCHA for you - you do not need to pass a token.\n\n"
                "Credits will be refunded if verification fails.",
                parse_mode="Markdown",
            )
        else:
            await update.message.reply_text(
                "🔐 **CAPTCHA Notice:**\n"
                "SheerID now requires a CAPTCHA token (hCaptcha/Turnstile) for verification.\n\n"
                "💡 **Option 1 - Manual token:**\n"
                f"Solve the CAPTCHA in your browser, extract the token from DevTools → Network tab,\n"
                f"then retry with:\n"
                f"`{command_name} <verification_url> <captcha_token>`\n\n"
                "🤖 **Option 2 - Automatic solving:**\n"
                "If the bot admin has configured CAPTCHA auto-solving "
                "(capsolver / 2captcha / anticaptcha / capmonster),\n"
                "the bot will attempt to solve it automatically.\n\n"
                "Credits will be refunded if verification fails.",
                parse_mode="Markdown",
            )

    semaphore = get_verification_semaphore(verification_type)

    try:
        async with semaphore:
            with verifier_class(verification_id) as verifier:
                result = await asyncio.to_thread(
                    verifier.verify, captcha_token=captcha_token
                )

        db.add_verification(
            user_id,
            verification_type,
            url,
            "success" if result["success"] else "failed",
            str(result),
            verification_id,
        )

        if result["success"]:
            result_msg = f"✅ {service_name} verification submitted successfully!\n\n"
            if result.get("pending"):
                result_msg += "✨ Document submitted, awaiting SheerID review\n"
                result_msg += (
                    "This confirms the step was accepted, not that SheerID has "
                    "approved the verification.\n"
                )
                result_msg += "⏱️ Estimated review time: a few minutes\n\n"
            if result.get("redirect_url"):
                result_msg += f"🔗 Redirect URL:\n{result['redirect_url']}"
            await _safe_edit_text(processing_msg, result_msg)
        else:
            db.add_balance(user_id, VERIFY_COST)
            error_msg = result.get("message", "Unknown error")
            # Provide specific guidance for CAPTCHA token errors (SheerID 2026 update)
            if _captcha_problem(result):
                await _safe_edit_text(
                    processing_msg,
                    _captcha_failure_message(result, command_name),
                    parse_mode="Markdown",
                )
            else:
                await _safe_edit_text(
                    processing_msg,
                    f"❌ Verification failed: {error_msg}\n\n"
                    f"Refunded {VERIFY_COST} credit(s)",
                )
    except Exception as e:
        logger.error("%s verification error: %s", service_name, e)
        db.add_balance(user_id, VERIFY_COST)
        await _safe_edit_text(
            processing_msg,
            f"❌ An error occurred during processing: {str(e)}\n\n"
            f"Refunded {VERIFY_COST} credit(s)",
        )


async def verify_command(update: Update, context: ContextTypes.DEFAULT_TYPE, db: Database):
    """Handle /verify command - Gemini One Pro."""
    await _handle_standard_verification(
        update, context, db, OneVerifier, "/verify", "gemini_one_pro", "Gemini One Pro",
        OneVerifier.parse_verification_id,
    )


async def verify2_command(update: Update, context: ContextTypes.DEFAULT_TYPE, db: Database):
    """Handle /verify2 command - ChatGPT Teacher K12."""
    await _handle_standard_verification(
        update, context, db, K12Verifier, "/verify2", "chatgpt_teacher_k12", "ChatGPT Teacher K12",
        K12Verifier.parse_verification_id,
    )


async def verify3_command(update: Update, context: ContextTypes.DEFAULT_TYPE, db: Database):
    """Handle /verify3 command - Spotify Student."""
    await _handle_standard_verification(
        update, context, db, SpotifyVerifier, "/verify3", "spotify_student", "Spotify Student",
        SpotifyVerifier.parse_verification_id,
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
    captcha_token = context.args[1] if len(context.args) > 1 else None
    user = db.get_user(user_id)
    if not user:
        await update.message.reply_text("Please register first using /start.")
        return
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
            with BoltnewVerifier(url, verification_id=verification_id) as verifier:
                result = await asyncio.to_thread(
                    verifier.verify, captcha_token=captcha_token
                )

        if not result.get("success"):
            db.add_balance(user_id, VERIFY_COST)
            error_msg = result.get("message", "Unknown error")
            if _captcha_problem(result):
                await _safe_edit_text(
                    processing_msg,
                    _captcha_failure_message(result, "/verify4"),
                    parse_mode="Markdown",
                )
            else:
                await _safe_edit_text(
                    processing_msg,
                    f"❌ Document submission failed: {error_msg}\n\n"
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
                    elif current_step == "error" or BaseSheerIDVerifier._error_ids(data):
                        logger.warning(
                            "Review failed: %s",
                            BaseSheerIDVerifier._error_ids(data),
                        )
                        return None

                await asyncio.sleep(interval)

            except Exception as e:
                logger.warning("Error polling reward code: %s", e)
                await asyncio.sleep(interval)


async def verify5_command(update: Update, context: ContextTypes.DEFAULT_TYPE, db: Database):
    """Handle /verify5 command - YouTube Student Premium."""
    await _handle_standard_verification(
        update, context, db, YouTubeVerifier, "/verify5", "youtube_student", "YouTube Student Premium",
        YouTubeVerifier.parse_verification_id,
    )


async def verify6_command(update: Update, context: ContextTypes.DEFAULT_TYPE, db: Database):
    """Handle /verify6 command - ChatGPT Military (Veteran/Active Duty)."""
    user_id = update.effective_user.id

    if db.is_user_blocked(user_id):
        await update.message.reply_text("You are blocked and cannot use this feature.")
        return

    if not db.user_exists(user_id):
        await update.message.reply_text("Please register first using /start.")
        return

    if not context.args:
        await update.message.reply_text(
            get_verify_usage_message("/verify6", "ChatGPT Military")
        )
        return

    url = context.args[0]
    captcha_token = context.args[1] if len(context.args) > 1 else None
    user = db.get_user(user_id)
    if not user:
        await update.message.reply_text("Please register first using /start.")
        return
    if user["balance"] < VERIFY_COST:
        await update.message.reply_text(
            get_insufficient_balance_message(user["balance"])
        )
        return

    verification_id = MilitaryVerifier.parse_verification_id(url)
    if not verification_id:
        await update.message.reply_text("Invalid SheerID URL. Please check and try again.")
        return

    if not db.deduct_balance(user_id, VERIFY_COST):
        await update.message.reply_text("Failed to deduct credits. Please try again later.")
        return

    processing_msg = await update.message.reply_text(
        f"🎖️ Starting ChatGPT Military verification...\n"
        f"Verification ID: {verification_id}\n"
        f"Deducted {VERIFY_COST} credit(s)\n\n"
        "Please wait, this may take 1-2 minutes..."
    )

    semaphore = get_verification_semaphore("chatgpt_military")

    try:
        async with semaphore:
            with MilitaryVerifier(verification_id) as verifier:
                result = await asyncio.to_thread(
                    verifier.verify, captcha_token=captcha_token
                )

        db.add_verification(
            user_id,
            "chatgpt_military",
            url,
            "success" if result["success"] else "failed",
            str(result),
            verification_id,
        )

        if result["success"]:
            result_msg = "✅ ChatGPT Military verification submitted successfully!\n\n"
            if result.get("pending"):
                result_msg += "✨ Document submitted, awaiting SheerID review\n"
                result_msg += (
                    "This confirms the step was accepted, not that SheerID has "
                    "approved the verification.\n"
                )
                result_msg += "⏱️ Estimated review time: a few minutes\n\n"
            if result.get("redirect_url"):
                result_msg += f"🔗 Redirect URL:\n{result['redirect_url']}"
            await _safe_edit_text(processing_msg, result_msg)
        else:
            db.add_balance(user_id, VERIFY_COST)
            error_msg = result.get("message", "Unknown error")
            if _captcha_problem(result):
                await _safe_edit_text(
                    processing_msg,
                    _captcha_failure_message(result, "/verify6"),
                    parse_mode="Markdown",
                )
            else:
                await _safe_edit_text(
                    processing_msg,
                    f"❌ Verification failed: {error_msg}\n\n"
                    f"Refunded {VERIFY_COST} credit(s)",
                )
    except Exception as e:
        logger.error("Military verification error: %s", e)
        db.add_balance(user_id, VERIFY_COST)
        await _safe_edit_text(
            processing_msg,
            f"❌ An error occurred during processing: {str(e)}\n\n"
            f"Refunded {VERIFY_COST} credit(s)",
        )


async def _handle_status_query(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
    db: Database,
    command_name: str,
):
    """Shared implementation for the status commands (/getV4Code, /check)."""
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
            f"Usage: {command_name} <verification_id>\n\n"
            f"Example: {command_name} 6929436b50d7dc18638890d0\n\n"
            "The verification_id is returned by the verification commands."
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
            elif current_step == "error" or BaseSheerIDVerifier._error_ids(data):
                error_ids = BaseSheerIDVerifier._error_ids(data)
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
        logger.error("Failed to fetch verification status: %s", e)
        await _safe_edit_text(
            processing_msg,
            f"❌ An error occurred while querying: {str(e)}\n\n"
            "Please try again later or contact an admin.",
        )


async def getV4Code_command(update: Update, context: ContextTypes.DEFAULT_TYPE, db: Database):
    """Handle /getV4Code command - fetch Bolt.new Teacher reward code."""
    await _handle_status_query(update, context, db, "/getV4Code")


async def check_command(update: Update, context: ContextTypes.DEFAULT_TYPE, db: Database):
    """Handle /check command - fetch the status of any verification."""
    await _handle_status_query(update, context, db, "/check")
