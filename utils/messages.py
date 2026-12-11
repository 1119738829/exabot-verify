"""Message Templates"""
import random
from typing import Sequence

from config import CHANNEL_URL, HELP_NOTION_URL, INVITE_REWARD, REGISTER_REWARD, VERIFY_COST, CHECKIN_REWARD


def pick(options: Sequence[str]) -> str:
    """Return one of several wordings, so repeated states do not repeat."""
    return random.choice(tuple(options))


def get_welcome_message(full_name: str, invited_by: bool = False) -> str:
    """Build the /start welcome message."""
    msg = (
        f"🎉 Welcome, {full_name}!\n"
        f"You have registered successfully and received {REGISTER_REWARD} credit(s).\n"
    )
    if invited_by:
        msg += f"Thanks for joining via an invite link — your referrer received {INVITE_REWARD} credit(s).\n"

    msg += (
        "\nThis bot automates SheerID verification workflows.\n"
        "Quick start:\n"
        "/about - Learn about bot features\n"
        "/balance - Check your credit balance\n"
        "/help - View all available commands\n\n"
        "Earn more credits:\n"
        "/qd - Daily check-in\n"
        "/invite - Invite friends\n"
        f"Join channel: {CHANNEL_URL}"
    )
    return msg


def get_about_message() -> str:
    """Build the /about message."""
    return (
        "🤖 SheerID Verification Bot\n"
        "\n"
        "Features:\n"
        "- Automated SheerID student/teacher/military verification\n"
        "- Supports Gemini One Pro, ChatGPT Teacher K12, Spotify Student, YouTube Student, Bolt.new Teacher, and ChatGPT Military\n"
        "\n"
        "Credits:\n"
        f"- Registration bonus: +{REGISTER_REWARD} credit(s)\n"
        f"- Daily check-in: +{CHECKIN_REWARD} credit(s)\n"
        f"- Referrals: +{INVITE_REWARD} credit(s) per user\n"
        "- Redeem keys via /use <key>\n"
        "- Buy credit packages via /buy\n"
        f"- Channel: {CHANNEL_URL}\n"
        "\n"
        "Usage:\n"
        "1. Start verification on the web page and copy the full verification URL\n"
        "2. Send /verify, /verify2, /verify3, /verify4, /verify5, or /verify6 followed by the URL\n"
        "   (/verify7 also works and uses an email inbox you own)\n"
        "3. Wait for processing to complete\n"
        "4. Bolt.new fetches the code automatically; use /getV4Code <verification_id> to query manually\n"
        "\n"
        "Send /help for the full command list."
    )


def get_help_message(is_admin: bool = False) -> str:
    """Build the /help message."""
    msg = (
        "📖 SheerID Verification Bot - Help\n"
        "\n"
        "User commands:\n"
        "/start - Register account\n"
        "/about - About this bot\n"
        "/balance - Check credit balance\n"
        f"/qd - Daily check-in (+{CHECKIN_REWARD} credit(s))\n"
        f"/invite - Get referral link (+{INVITE_REWARD} credit(s)/user)\n"
        "/use <key> - Redeem a credit key\n"
        "/buy [package] - Buy credit packages with Telegram Stars / Payments "
        "(lists the packages without an argument)\n"
        "/orders - Show your payment orders\n"
        f"/verify <url> - Gemini One Pro verification (-{VERIFY_COST} credit(s))\n"
        f"/verify2 <url> - ChatGPT Teacher K12 verification (-{VERIFY_COST} credit(s))\n"
        f"/verify3 <url> - Spotify Student verification (-{VERIFY_COST} credit(s))\n"
        "/verify4 <url> - Bolt.new Teacher verification (closed)\n"
        f"/verify5 <url> - YouTube Student Premium verification (-{VERIFY_COST} credit(s))\n"
        f"/verify6 <url> - ChatGPT Military verification (-{VERIFY_COST} credit(s))\n"
        "/verify7 <url> - Gemini One Pro with your own email (-2 credit(s)); "
        "the bot asks for the name, the address and the SheerID code\n"
        "/getV4Code <verification_id> - Fetch Bolt.new verification code\n"
        "/check <verification_id> - Check the status of any verification\n"
        "/history - Show your recent verifications\n"
        "/help - Show this help message\n"
        f"Troubleshooting guide: {HELP_NOTION_URL}\n"
    )

    if is_admin:
        msg += (
            "\nAdmin commands:\n"
            "/addbalance <user_id> <amount> - Add user credits\n"
            "/block <user_id> - Block user\n"
            "/white <user_id> - Unblock user\n"
            "/blacklist - View blocked users\n"
            "/genkey <key> <credits> [max_uses] [expire_days] - Generate redeem key\n"
            "/listkeys - List redeem keys\n"
            "/broadcast <text> - Broadcast message to all users\n"
            "/programs - Show platform program IDs and CAPTCHA status\n"
            "/health - Show database, CAPTCHA and concurrency status\n"
            "/setprogram <platform> <program_id> - Update a platform program ID\n"
            "/resetprogram <platform> - Remove a program ID override\n"
            "/cleanhistory [days|all] - Delete old verification records\n"
            "/confirmorder <order_id> [reference] - Confirm a manual payment\n"
            "/cancelorder <order_id> - Cancel a pending payment order\n"
            "/refundorder <order_id> [stars] - Refund a paid order "
            "(Telegram Stars are refunded via Telegram)\n"
            "/paystats - Show payment status and order totals\n"
            "/setpackages <json> - Update the credit packages\n"
            "/resetpackages - Restore the default credit packages\n"
        )

    return msg


def get_insufficient_balance_message(current_balance: int) -> str:
    """Build the insufficient credits message."""
    return (
        f"Insufficient credits! Required: {VERIFY_COST}, current balance: {current_balance}.\n\n"
        "Ways to earn credits:\n"
        "- Daily check-in: /qd\n"
        "- Invite friends: /invite\n"
        "- Redeem a key: /use <key>\n"
        "- Buy a package: /buy (Telegram Stars or your admin's payment method)"
    )


def get_verify_usage_message(command: str, service_name: str) -> str:
    """Build usage instructions for a verification command."""
    return (
        f"Usage: {command} <SheerID URL> [captcha_token]\n\n"
        "Example:\n"
        f"{command} https://services.sheerid.com/verify/xxx/?verificationId=xxx\n\n"
        "How to get the URL:\n"
        f"1. Visit the {service_name} verification page\n"
        "2. Start the verification flow\n"
        "3. Copy the full URL from your browser address bar\n"
        f"4. Submit it with {command}\n\n"
        "A CAPTCHA rejection stops the attempt. Continue on the official verification page;\n"
        "do not copy or reuse a token from a submitted request. Authorized test input:\n"
        f"{command} <verification_url> <captcha_token>"
    )
