"""Google One verification with a mailbox the user can open.

SheerID's email step sends a code to the address written on the student card.
The bot cannot read a real school mailbox, so this command asks the user for
the address first and for the code later, then finishes the step with it.
"""
import asyncio
import logging
import queue
import re
from typing import Dict, Optional

import httpx

from telegram import Update
from telegram.ext import ContextTypes

from database_mysql import Database
from handlers.verify_commands import (
    _history_status,
    _safe_edit_text,
    _short_reason,
    _status_editor,
    _step_failure_message,
    _submission_message,
)
from one.name_generator import NameGenerator
from one.sheerid_verifier import SheerIDVerifier as OneVerifier
from utils import temp_email
from utils.checks import reject_group_command
from utils.verification_progress import run_with_progress

logger = logging.getLogger(__name__)

# This command costs more than a normal run because a person answers two
# questions during it, and the bot waits for that person.
COST = 2
CODE_WAIT_SECONDS = 900
SERVICE_NAME = "Gemini One Pro (your own email)"
VERIFICATION_TYPE = "gemini_one_pro"

EMAIL = re.compile(r"^[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}$")
DOMAIN_ONLY = re.compile(r"^@[A-Za-z0-9.-]+\.[A-Za-z]{2,}$")
PLAIN_CODE = re.compile(r"^[A-Za-z0-9_-]{4,64}$")

# One open question per user: "details" waits for the name and address,
# "code" waits for the code from the mailbox.
_sessions: Dict[int, dict] = {}

ASK_DETAILS = (
    "✅ Link accepted. Nothing was charged yet.\n\n"
    "The name for the student card is: {first_name} {last_name}\n"
    "You can make the email address for this name and send it to the bot.\n\n"
    "Send the email address:\n"
    "alina.trak@campus.agp.edu.pl\n\n"
    "Or send only the part after the @, and the bot builds the rest:\n"
    "@soma.edu.pl  →  {local}@soma.edu.pl\n\n"
    "If you want a different name, send your own name first:\n"
    "Your Name | your.address@school.edu.pl\n\n"
"⚠️ The address must be an inbox YOU can open right now.\n"
    "SheerID sends its code there. If the address is a name you invented on a "
    "school domain, the code goes to a stranger and you never see it.\n"
    "Do not send an address that belongs to someone else.\n\n"
    f"Cost: {COST} credit(s), taken when you send the address."
)

# A made-up school address looks valid, but no message can reach it. The run
# then waits 15 minutes for a code that SheerID cannot deliver.
ADDRESS_CANNOT_RECEIVE = (
    "❌ No mail server answers for {domain}\n\n"
    "SheerID sends its code to {email}, so a made-up address never receives it.\n"
    "Send an address you can open now (a real school inbox you own).\n\n"
    "No credit was taken."
)

ASK_DETAILS_AGAIN = (
    "I could not read that. Send the name and the email address in this format:\n"
    "Alina Trak | alina.trak@campus.agp.edu.pl\n\n"
    "Or send only the address, and the bot picks a name:\n"
    "alina.trak@campus.agp.edu.pl"
)

ASK_CODE = (
    "📧 SheerID sent a code to {email}\n\n"
    "Open that inbox and send the bot the link from the SheerID email.\n"
    "You can also send the code alone.\n"
    "Paste the whole email text if the link is broken.\n\n"
    "If the mail is not there: open the SheerID link in a browser and press "
    "'Resend email'. Also check the Spam folder.\n\n"
    "The bot waits up to {minutes} minutes."
)

ASK_CODE_AGAIN = (
    "⚠️ SheerID did not accept that code. The verification is still open.\n\n"
    "Open the SheerID email again and copy the code exactly.\n"
    "Check that no digit is missing.\n\n"
    "The bot waits {minutes} more minutes."
)

# A link that was already waiting at the email step keeps the address from its
# earlier try. SheerID sent that code there and does not mail the new address,
# so the user must ask for a new code from the link page itself.
ASK_CODE_OLD_LINK = (
    "⚠️ This link was already waiting for an email code before this run.\n"
    "SheerID sent that code to: {address}\n"
    "It will not send a new one to {email} by itself.\n\n"
    "If you can open that inbox: open the SheerID link in a browser, "
    "press 'Resend email', then send me the new code.\n"
    "If you cannot: open the offer page again for a new link.\n\n"
    "The bot waits up to {minutes} minutes."
)


# The answer per domain is kept, because the user can send an address again.
_domain_cache: Dict[str, bool] = {}


def _has_record(client: httpx.Client, domain: str, record_type: str) -> Optional[bool]:
    """Ask a public DNS resolver whether a record type exists (no key needed)."""
    response = client.get(
        "https://cloudflare-dns.com/dns-query",
        params={"name": domain, "type": record_type},
        headers={"Accept": "application/dns-json"},
    )
    if response.status_code != 200:
        return None
    data = response.json()
    if data.get("Status") not in (0, 3):
        return None
    return bool(data.get("Answer"))


def domain_can_receive_mail(address: str, timeout: float = 5.0) -> Optional[bool]:
    """Return True when the address's domain has a mail server.

    False means no message can reach the address, so the code would never
    arrive. None means the check failed; the run is then allowed, because a
    network problem must not block a real inbox.
    """
    domain = (address or "").rpartition("@")[2].strip().lower()
    if not domain:
        return None
    if domain in _domain_cache:
        return _domain_cache[domain]
    result: Optional[bool] = None
    try:
        with httpx.Client(timeout=timeout) as client:
            result = _has_record(client, domain, "MX")
            if result is False:
                # A domain can still take mail through its A record.
                result = _has_record(client, domain, "A")
    except Exception as exc:  # a DNS problem must not block the run
        logger.info("Mail server check for %s skipped (%s)", domain, exc)
        result = None
    if result is not None:
        _domain_cache[domain] = result
    return result


def _local_part(first_name: str, last_name: str) -> str:
    """Build the part before @ from the name: 'alina.trak'."""
    text = f"{first_name}.{last_name}".lower()
    local = re.sub(r"[^a-z0-9]+", ".", text).strip(".")
    return local or "student"


def build_address(email_part: str, first_name: str, last_name: str) -> Optional[str]:
    """Complete a bare '@domain' with the name, or keep a full address."""
    part = (email_part or "").strip()
    if DOMAIN_ONLY.match(part):
        if not first_name:
            return None
        return f"{_local_part(first_name, last_name)}{part.lower()}"
    return part.lower() if EMAIL.match(part) else None


def parse_details(
    text: str, default_first: str = "", default_last: str = ""
) -> Optional[Dict[str, str]]:
    """Read 'First Last | email', 'email | First Last', or an email alone.

    The name is optional: the bot already offered one in its first message, so
    an address alone keeps that name.
    """
    parts = [part.strip() for part in re.split(r"[|,;]", text or "") if part.strip()]
    if not parts or len(parts) > 2:
        return None
    email_part = ""
    name_part = ""
    for part in parts:
        if "@" in part:
            if email_part:
                return None
            email_part = part
        else:
            if name_part:
                return None
            name_part = part
    if not email_part:
        return None
    words = [word for word in re.split(r"\s+", name_part) if word]
    first_name = words[0] if words else ""
    last_name = " ".join(words[1:])
    if not first_name:
        first_name, last_name = default_first.strip(), default_last.strip()
    if not first_name:
        # A full address was given without a name: pick one, as the other
        # commands do. A bare '@domain' still needs the name from the user.
        if EMAIL.match(email_part.strip()):
            name = NameGenerator.generate()
            first_name = name["first_name"]
            last_name = name["last_name"]
    elif not last_name:
        last_name = NameGenerator.generate()["last_name"]
    address = build_address(email_part, first_name, last_name)
    if not address:
        return None
    return {"first_name": first_name, "last_name": last_name, "email": address}


def _code_from_text(text: str) -> Optional[str]:
    """Return the email token, the link's token, or a plain code."""
    token = temp_email.extract_email_token(text)
    if token:
        return token
    candidate = (text or "").strip()
    return candidate if PLAIN_CODE.match(candidate) else None


async def verify7_command(
    update: Update, context: ContextTypes.DEFAULT_TYPE, db: Database
):
    """Handle /verify7 - Gemini One Pro with an inbox the user can open."""
    if await reject_group_command(update):
        return

    user_id = update.effective_user.id

    if db.is_user_blocked(user_id):
        await update.message.reply_text("You are blocked and cannot use this feature.")
        return

    if not db.user_exists(user_id):
        await update.message.reply_text("Please register first using /start.")
        return

    open_question = _sessions.get(user_id) or {}
    if open_question.get("awaiting") == "code":
        await update.message.reply_text(
            "One of your verifications is waiting for the SheerID code.\n"
            "Send that code, or send /cancel to stop it before you start another."
        )
        return

    if not context.args:
        await update.message.reply_text(
            "Usage: /verify7 <SheerID URL>\n\n"
            "Gemini One Pro only. This command writes a name the bot picks and "
            "your own email address on the student card.\n"
            "When SheerID sends a code to that inbox, the bot asks you for it.\n\n"
            f"Cost: {COST} credit(s)."
        )
        return

    url = context.args[0]
    user = db.get_user(user_id)
    if not user:
        await update.message.reply_text("Please register first using /start.")
        return
    if user["balance"] < COST:
        await update.message.reply_text(
            f"This command costs {COST} credit(s). Your balance is "
            f"{user['balance']}.\nNo credit was taken."
        )
        return

    verification_id = OneVerifier.parse_verification_id(url)
    if not verification_id:
        await update.message.reply_text("Invalid SheerID URL. Please check and try again.")
        return

    # This command supplies the emailed code itself, so a link that is already
    # at the email step is usable here.
    problem = OneVerifier.link_problem(verification_id, allow_email_loop=True)
    if problem:
        await update.message.reply_text(problem)
        return

    name = NameGenerator.generate()
    _sessions[user_id] = {
        "url": url,
        "verification_id": verification_id,
        "chat_id": update.effective_chat.id,
        "awaiting": "details",
        "code_queue": None,
        "name": {"first_name": name["first_name"], "last_name": name["last_name"]},
    }
    local = _local_part(name["first_name"], name["last_name"])
    await update.message.reply_text(
        f"Verification ID: {verification_id}\n\n"
        + ASK_DETAILS.format(
            first_name=name["first_name"], last_name=name["last_name"], local=local
        )
    )


async def manual_email_reply(
    update: Update, context: ContextTypes.DEFAULT_TYPE, db: Database
):
    """Read the details, the SheerID code, or a cancel message."""
    user_id = update.effective_user.id
    session = _sessions.get(user_id)
    if not session:
        return

    text = (update.message.text or "").strip()
    if not text:
        return

    if text.lower() in ("/cancel", "cancel", "إلغاء"):
        _sessions.pop(user_id, None)
        box = session.get("code_queue")
        if box is not None:
            box.put("")
        await update.message.reply_text(
            "Stopped.\nThe verification link stays open at SheerID; "
            "run the command again with the same link when you are ready."
        )
        return

    if session["awaiting"] == "code":
        token = _code_from_text(text)
        if not token:
            await update.message.reply_text(
                "I could not find a SheerID code in that message.\n"
                "Send the link from the SheerID email, or the code alone."
            )
            return
        box = session.get("code_queue")
        if box is not None:
            box.put(token)
        _sessions.pop(user_id, None)
        await update.message.reply_text("Code received. Finishing the verification...")
        return

    name = session.get("name") or {}
    details = parse_details(
        text, name.get("first_name", ""), name.get("last_name", "")
    )
    if not details:
        await update.message.reply_text(ASK_DETAILS_AGAIN)
        return

    reachable = await asyncio.to_thread(domain_can_receive_mail, details["email"])
    if reachable is False:
        domain = details["email"].rpartition("@")[2]
        await update.message.reply_text(
            ADDRESS_CANNOT_RECEIVE.format(email=details["email"], domain=domain)
        )
        return

    _sessions.pop(user_id, None)
    asyncio.create_task(_run(update, context, db, session, details))


async def _run(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
    db: Database,
    session: dict,
    details: Dict[str, str],
) -> None:
    """Start the run, ask for the code when SheerID asks for it, then report."""
    user_id = update.effective_user.id
    chat_id = session["chat_id"]
    verification_id = session["verification_id"]
    loop = asyncio.get_running_loop()

    if not db.deduct_balance(user_id, COST):
        await context.bot.send_message(
            chat_id, "Failed to deduct credits. Please try again later."
        )
        return

    status = await context.bot.send_message(
        chat_id,
        f"🔄 {SERVICE_NAME}\n"
        f"Verification ID: {verification_id}\n"
        f"Email: {details['email']}\n"
        f"Deducted {COST} credit(s)\n\n"
        "Starting...",
    )

    asked: list = []
    # The verifier is built inside the worker thread, so its state is read
    # through this holder when the code question is written.
    running: Dict[str, object] = {}

    def ask_for_code() -> Optional[str]:
        """Send the request, then block this worker until the user answers.

        The session leaves the table when the details arrive, so it is put back
        here. Without it the code reply finds no open question and is dropped.
        """
        box: "queue.Queue[str]" = queue.Queue(maxsize=1)
        session["code_queue"] = box
        session["awaiting"] = "code"
        _sessions[user_id] = session
        asked.append(1)
        verifier = running.get("verifier")
        if getattr(verifier, "email_loop_preexisting", False):
            text = ASK_CODE_OLD_LINK.format(
                address=getattr(verifier, "email_loop_address", "")
                or "the address used in the earlier try",
                email=details["email"],
                minutes=CODE_WAIT_SECONDS // 60,
            )
        else:
            text = (
                ASK_CODE.format(email=details["email"], minutes=CODE_WAIT_SECONDS // 60)
                if len(asked) == 1
                else ASK_CODE_AGAIN.format(minutes=CODE_WAIT_SECONDS // 60)
            )
        asyncio.run_coroutine_threadsafe(
            context.bot.send_message(chat_id, text),
            loop,
        )
        try:
            return box.get(timeout=CODE_WAIT_SECONDS) or None
        except queue.Empty:
            logger.warning("No SheerID email code from the user in time")
            return None
        finally:
            session["code_queue"] = None
            if _sessions.get(user_id) is session:
                _sessions.pop(user_id, None)

    def work() -> dict:
        with OneVerifier(verification_id) as verifier:
            running["verifier"] = verifier
            verifier.email_token_provider = ask_for_code
            return verifier.verify(
                first_name=details["first_name"] or None,
                last_name=details["last_name"] or None,
                email=details["email"],
            )

    try:
        result = await run_with_progress(
            work, _status_editor(status, SERVICE_NAME, verification_id)
        )

        db.add_verification(
            user_id,
            VERIFICATION_TYPE,
            session["url"],
            _history_status(result),
            str(result),
            result.get("verification_id") or verification_id,
        )

        if result["success"]:
            await _safe_edit_text(status, _submission_message(result, SERVICE_NAME))
        else:
            db.add_balance(user_id, COST)
            if result.get("step_error"):
                await _safe_edit_text(status, _step_failure_message(result))
            else:
                await _safe_edit_text(
                    status,
                    f"❌ {SERVICE_NAME}: verification failed\n"
                    f"Verification ID: {verification_id}\n"
                    f"Reason: {_short_reason(result.get('message', 'Unknown error'))}\n\n"
                    f"Refunded {COST} credit(s); this does not refund any solver fee.",
                )
    except Exception as exc:
        logger.error("%s verification error: %s", SERVICE_NAME, exc)
        db.add_balance(user_id, COST)
        await _safe_edit_text(
            status,
            f"❌ {SERVICE_NAME}: verification stopped before it finished\n"
            f"Verification ID: {verification_id}\n"
            f"Reason: {_short_reason(exc)}\n\n"
            f"Refunded {COST} credit(s); this does not refund any solver fee.",
        )
