"""Payment Command Handlers - buying credits, orders and admin settlement.

Payments are settled in three ways:

* **Telegram Stars** (``PAYMENT_PROVIDER=stars``) - the bot sends an ``XTR``
  invoice with no provider token; Telegram charges the Stars and the bot grants
  the credits from the ``successful_payment`` update (exactly once, enforced by
  the ``pending -> paid`` database transition).
* **Telegram Payments** (``PAYMENT_PROVIDER=telegram``) - same flow with a fiat
  currency and a provider token from @BotFather.
* **Manual** (``PAYMENT_PROVIDER=manual``) - the bot only shows the payment
  details; an admin settles the order with ``/confirmorder``.
"""
import json
import logging
from typing import Tuple

from telegram import Update
from telegram.ext import ContextTypes

from config import ADMIN_USER_ID
from database_mysql import Database
from utils import payments
from utils.checks import reject_group_command

logger = logging.getLogger(__name__)

STATUS_ICONS = {
    payments.STATUS_PENDING: "⏳",
    payments.STATUS_PAID: "✅",
    payments.STATUS_CANCELLED: "🚫",
    payments.STATUS_REFUNDED: "↩️",
}


def _format_order(order: dict) -> str:
    """Build a one-line payment order summary."""
    icon = STATUS_ICONS.get(order.get("status"), "•")
    provider = str(order.get("provider") or "").strip().lower()
    provider_tag = f" ({provider})" if provider else ""
    refund_tag = ""
    if order.get("refunded_at"):
        refund_tag = " - ⭐ refunded on Telegram"
    return (
        f"{icon} {order.get('order_id')} - {order.get('package_id')}{provider_tag}\n"
        f"   {order.get('credits')} credit(s) - "
        f"{payments.format_price(order.get('amount'), order.get('currency'))} "
        f"[{order.get('status')}]{refund_tag}"
    )


async def _refund_stars_payment(
    context: ContextTypes.DEFAULT_TYPE, order: dict
) -> Tuple[bool, str]:
    """Refund a Telegram Stars charge through ``refundStarPayment``.

    Returns ``(ok, error)``. ``error`` is a short, secret free description that
    is safe to show to the administrator.
    """
    order_id = order.get("order_id")
    charge_id = str(order.get("provider_ref") or "").strip()
    user_id = order.get("user_id")
    if not charge_id:
        return False, "the order has no Telegram charge id"
    if not user_id:
        return False, "the order has no buyer"

    bot = getattr(context, "bot", None)
    refund = getattr(bot, "refund_star_payment", None)
    if refund is None:
        return False, "this python-telegram-bot version cannot refund Telegram Stars"

    try:
        await refund(user_id=int(user_id), telegram_payment_charge_id=charge_id)
    except Exception as e:
        message = str(e)
        lowered = message.lower()
        # Telegram answers with an error when the charge was already refunded;
        # that is not a failure for us, the money is back with the user.
        if "already" in lowered and "refund" in lowered:
            logger.info("Stars charge %s was already refunded by Telegram", charge_id)
            return True, ""
        logger.error("Telegram Stars refund failed for order %s: %s", order_id, e)
        return False, message[:200]
    return True, ""


async def _notify_user(context: ContextTypes.DEFAULT_TYPE, user_id: int, text: str) -> None:
    """Best-effort notification to a user (never breaks an admin command)."""
    try:
        await context.bot.send_message(chat_id=user_id, text=text)
    except Exception as e:
        logger.warning("Failed to notify user %s: %s", user_id, e)


async def _notify_admin(context: ContextTypes.DEFAULT_TYPE, text: str) -> None:
    """Best-effort alert to the administrator about a payment that needs a human."""
    if not ADMIN_USER_ID:
        return
    try:
        await context.bot.send_message(chat_id=ADMIN_USER_ID, text=text)
    except Exception as e:
        logger.warning("Failed to notify the administrator: %s", e)


async def buy_command(update: Update, context: ContextTypes.DEFAULT_TYPE, db: Database):
    """Handle /buy - list credit packages or start a payment for one."""
    if await reject_group_command(update):
        return

    user_id = update.effective_user.id

    if db.is_user_blocked(user_id):
        await update.message.reply_text("You are blocked and cannot use this feature.")
        return

    if not db.user_exists(user_id):
        await update.message.reply_text("Please register first using /start.")
        return

    provider = payments.get_provider()
    if provider == payments.PROVIDER_DISABLED:
        await update.message.reply_text(
            "Purchasing credits is currently disabled. Please contact the administrator."
        )
        return

    if not context.args:
        await update.message.reply_text(payments.describe_packages(db=db, provider=provider))
        return

    package = payments.get_package(context.args[0], db=db)
    if not package:
        await update.message.reply_text(
            f"Unknown package '{context.args[0]}'.\n\n"
            f"{payments.describe_packages(db=db, provider=provider)}"
        )
        return

    if not payments.is_payment_ready(provider):
        await update.message.reply_text(
            "Telegram Payments is not configured on this bot yet "
            "(the provider token is missing), so credits cannot be bought right now.\n"
            "Please contact the administrator."
        )
        return

    amount, currency = payments.get_order_amount(package, provider)
    order_id = db.create_payment_order(
        user_id,
        package["id"],
        package["credits"],
        amount,
        currency,
        provider,
    )
    if not order_id:
        await update.message.reply_text(
            "Could not create the payment order. Please try again later."
        )
        return

    if provider in payments.INVOICE_PROVIDERS:
        try:
            await update.message.reply_invoice(
                **payments.build_invoice_kwargs(package, order_id, provider)
            )
        except Exception as e:
            logger.error("Failed to send invoice for order %s: %s", order_id, e)
            db.cancel_payment_order(order_id)
            await update.message.reply_text(
                "Could not create the payment invoice. The order was cancelled, "
                "please try again later."
            )
            return

        if provider == payments.PROVIDER_STARS:
            note = (
                f"⭐ Telegram Stars invoice sent for order {order_id}.\n"
                f"{package['credits']} credit(s) - "
                f"{payments.format_price(amount, currency)}.\n"
                "The credits are added automatically as soon as Telegram confirms the payment.\n"
                "Track your orders with /orders."
            )
        else:
            note = (
                f"🧾 Invoice sent for order {order_id}.\n"
                f"{package['credits']} credit(s) - "
                f"{payments.format_price(amount, currency)}.\n"
                "The credits are added automatically as soon as the payment succeeds.\n"
                "Track your orders with /orders."
            )
        try:
            await update.message.reply_text(note)
        except Exception as e:  # the invoice is already sent - never fail because of this
            logger.warning("Could not send the order note for %s: %s", order_id, e)
        return

    # Manual provider: show the payment details and the order id
    instructions = payments.get_payment_instructions()
    await update.message.reply_text(
        f"🧾 Payment order created\n\n"
        f"Order: {order_id}\n"
        f"Package: {package['name']}\n"
        f"Credits: {package['credits']}\n"
        f"Amount: {payments.format_price(amount, currency)}\n\n"
        f"{instructions or 'Payment instructions: contact the administrator.'}\n\n"
        f"Send the order id ({order_id}) with your payment. The credits are added "
        "as soon as the payment is confirmed.\n"
        "Track your orders with /orders."
    )


async def orders_command(update: Update, context: ContextTypes.DEFAULT_TYPE, db: Database):
    """Handle /orders - show the user's payment orders."""
    if await reject_group_command(update):
        return

    user_id = update.effective_user.id

    if db.is_user_blocked(user_id):
        await update.message.reply_text("You are blocked and cannot use this feature.")
        return

    if not db.user_exists(user_id):
        await update.message.reply_text("Please register first using /start.")
        return

    orders = db.get_user_payment_orders(user_id, limit=10) or []
    if not orders:
        await update.message.reply_text(
            "📭 No payment orders yet.\nBuy credits with /buy <package>."
        )
        return

    lines = ["🧾 Your payment orders", ""]
    lines.extend(_format_order(order) for order in orders)
    await update.message.reply_text("\n".join(lines))


async def precheckout_callback(
    update: Update, context: ContextTypes.DEFAULT_TYPE, db: Database
):
    """Validate a Telegram pre-checkout query before any money or Stars move.

    Telegram requires an answer within 10 seconds; anything unexpected is
    answered with ``ok=False`` so a malformed or stale invoice can never be
    paid. The same validation covers Telegram Stars (``XTR``) and fiat
    Telegram Payments.
    """
    query = update.pre_checkout_query
    if query is None:
        logger.warning("Pre-checkout update without a pre_checkout_query; ignoring")
        return

    order_id = (query.invoice_payload or "").strip()
    order = db.get_payment_order(order_id) if order_id else None

    async def _refuse(reason: str, error_message: str) -> None:
        logger.warning(
            "Refused pre-checkout for order %s: %s", order_id or "<empty>", reason
        )
        await query.answer(ok=False, error_message=error_message)

    if not order:
        await _refuse("unknown order", "Unknown order. Please start again with /buy.")
        return

    payer_id = getattr(query.from_user, "id", None)
    if payer_id is None or order.get("user_id") != payer_id:
        await _refuse("order belongs to another user", "This order belongs to another user.")
        return

    if order.get("status") != payments.STATUS_PENDING:
        await _refuse(
            f"order is {order.get('status')}", "This order is no longer payable."
        )
        return

    provider = str(order.get("provider") or "").strip().lower()
    if provider not in payments.INVOICE_PROVIDERS:
        await _refuse(
            f"order provider is {provider!r}",
            "This order cannot be paid inside Telegram. Please start again with /buy.",
        )
        return

    order_currency = str(order.get("currency") or "").upper()
    query_currency = str(query.currency or "").upper()

    if provider == payments.PROVIDER_STARS and query_currency != payments.STARS_CURRENCY:
        await _refuse(
            f"Stars order paid in {query_currency!r}",
            "This order must be paid with Telegram Stars. Please start again with /buy.",
        )
        return

    if provider == payments.PROVIDER_TELEGRAM and query_currency == payments.STARS_CURRENCY:
        await _refuse(
            "fiat order paid in Telegram Stars",
            "This order must be paid with the invoice currency. Please start again with /buy.",
        )
        return

    if order_currency != query_currency or int(order.get("amount") or 0) != int(
        query.total_amount or 0
    ):
        logger.warning(
            "Pre-checkout amount mismatch for order %s: order=%s %s, query=%s %s",
            order_id,
            order.get("amount"),
            order_currency,
            query.total_amount,
            query_currency,
        )
        await _refuse(
            "amount or currency mismatch",
            "The price has changed. Please start again with /buy.",
        )
        return

    await query.answer(ok=True)


async def successful_payment_handler(
    update: Update, context: ContextTypes.DEFAULT_TYPE, db: Database
):
    """Grant the credits of a completed Telegram (Stars or fiat) payment once.

    The ``pending -> paid`` transition and the balance update run in a single
    database transaction, so a duplicated update from Telegram, a retried poll
    or a double tap can never add the credits twice.
    """
    message = getattr(update, "message", None)
    payment = getattr(message, "successful_payment", None)
    if payment is None:
        logger.warning("successful_payment handler called without a payment; ignoring")
        return

    order_id = (payment.invoice_payload or "").strip()
    charge_id = str(getattr(payment, "telegram_payment_charge_id", "") or "")
    provider_charge_id = str(getattr(payment, "provider_payment_charge_id", "") or "")
    user_id = getattr(getattr(update, "effective_user", None), "id", None)
    currency = str(getattr(payment, "currency", "") or "").upper()
    total_amount = int(getattr(payment, "total_amount", 0) or 0)

    logger.info(
        "Payment received: order=%s charge=%s currency=%s amount=%s provider_charge=%s",
        order_id or "<empty>",
        charge_id or "<none>",
        currency or "<none>",
        total_amount,
        provider_charge_id or "<none>",
    )

    order = db.get_payment_order(order_id) if order_id else None

    if order:
        # Defence in depth: the pre-checkout already validated all of this, but
        # a forged/replayed update must never credit another user's order.
        if user_id is not None and order.get("user_id") != user_id:
            logger.error(
                "Refusing payment for order %s: it belongs to user %s, not %s",
                order_id,
                order.get("user_id"),
                user_id,
            )
            await message.reply_text(
                "⚠️ This payment does not belong to your account. "
                "Please contact the administrator."
            )
            await _notify_admin(
                context,
                f"⚠️ Payment rejected: order {order_id} belongs to user "
                f"{order.get('user_id')} but was paid by {user_id}.",
            )
            return

        order_currency = str(order.get("currency") or "").upper()
        order_amount = int(order.get("amount") or 0)
        if (currency and order_currency and currency != order_currency) or (
            total_amount and order_amount and total_amount != order_amount
        ):
            logger.error(
                "Refusing payment for order %s: paid %s %s but the order is %s %s",
                order_id,
                total_amount,
                currency,
                order_amount,
                order_currency,
            )
            await message.reply_text(
                f"⚠️ The payment amount does not match order {order_id}.\n"
                "Nothing was credited. Please contact the administrator with this order id."
            )
            await _notify_admin(
                context,
                f"⚠️ Payment mismatch: order {order_id} is {order_amount} "
                f"{order_currency} but {total_amount} {currency} was paid "
                f"(charge {charge_id or 'unknown'}). Nothing was credited.",
            )
            return
    elif order_id:
        logger.error("Payment received for unknown order %s", order_id)

    result = db.mark_payment_order_paid(order_id, provider_ref=charge_id)

    if result == payments.RESULT_GRANTED:
        order = order or db.get_payment_order(order_id) or {}
        user = (db.get_user(user_id) or {}) if user_id is not None else {}
        is_stars = payments.is_stars_order(order) if order else False
        header = "⭐ Telegram Stars payment received!" if is_stars else "✅ Payment received!"
        await message.reply_text(
            f"{header}\n"
            f"Order: {order_id}\n"
            f"Credits added: {order.get('credits', '?')}\n"
            f"Current balance: {user.get('balance', '?')}"
        )
    elif result == payments.RESULT_ALREADY_PAID:
        await message.reply_text(
            f"✅ Order {order_id} was already paid and its credits were added before."
        )
    else:
        logger.error(
            "Payment received for order %s but recording returned %r", order_id, result
        )
        await message.reply_text(
            f"⚠️ Your payment was received but could not be recorded automatically.\n"
            f"Please contact the administrator with order id: {order_id}"
        )
        admin_text = (
            f"⚠️ A payment could not be recorded automatically ({result}).\n"
            f"Order: {order_id or 'unknown'}\n"
            f"User: {user_id}\n"
            f"Paid: {total_amount} {currency} (charge {charge_id or 'unknown'})\n"
        )
        if order_id:
            admin_text += (
                "Check the payment in Telegram and settle it with "
                f"/confirmorder {order_id}."
            )
        else:
            admin_text += "Check the payment in Telegram and settle it manually."
        await _notify_admin(context, admin_text)


async def confirmorder_command(
    update: Update, context: ContextTypes.DEFAULT_TYPE, db: Database
):
    """Handle /confirmorder - confirm a manual payment and grant credits."""
    if await reject_group_command(update):
        return

    if update.effective_user.id != ADMIN_USER_ID:
        await update.message.reply_text("You are not authorized to use this command.")
        return

    if not context.args:
        await update.message.reply_text(
            "Usage: /confirmorder <order_id> [reference]\n\n"
            "Example: /confirmorder PAY-A1B2C3D4E5 TX12345"
        )
        return

    order_id = context.args[0].strip()
    reference = context.args[1].strip() if len(context.args) > 1 else ""

    order = db.get_payment_order(order_id)
    if not order:
        await update.message.reply_text(f"Order {order_id} does not exist.")
        return

    stars_warning = ""
    if payments.is_stars_order(order) and order.get("status") == payments.STATUS_PENDING:
        stars_warning = (
            "⚠️ This is a Telegram Stars order - it settles automatically.\n"
            "Only confirm it if the Stars were really charged and the automatic "
            "settlement failed.\n\n"
        )

    result = db.mark_payment_order_paid(order_id, provider_ref=reference)
    if result == payments.RESULT_GRANTED:
        await update.message.reply_text(
            f"{stars_warning}"
            f"✅ Order {order_id} confirmed.\n"
            f"{order.get('credits')} credit(s) added to user {order.get('user_id')}."
        )
        await _notify_user(
            context,
            order.get("user_id"),
            f"✅ Your payment for order {order_id} was confirmed.\n"
            f"{order.get('credits')} credit(s) were added to your balance.",
        )
    elif result == payments.RESULT_ALREADY_PAID:
        await update.message.reply_text(
            f"Order {order_id} was already paid - no credits were added twice."
        )
    elif result == payments.RESULT_NOT_PENDING:
        await update.message.reply_text(
            f"Order {order_id} is {order.get('status')} and can no longer be confirmed."
        )
    else:
        await update.message.reply_text(
            f"Failed to confirm order {order_id}. Please try again later."
        )


async def cancelorder_command(
    update: Update, context: ContextTypes.DEFAULT_TYPE, db: Database
):
    """Handle /cancelorder - cancel a pending payment order."""
    if await reject_group_command(update):
        return

    if update.effective_user.id != ADMIN_USER_ID:
        await update.message.reply_text("You are not authorized to use this command.")
        return

    if not context.args:
        await update.message.reply_text("Usage: /cancelorder <order_id>")
        return

    order_id = context.args[0].strip()
    result = db.cancel_payment_order(order_id)

    if result == payments.RESULT_GRANTED:
        await update.message.reply_text(f"🚫 Order {order_id} cancelled.")
    elif result == payments.RESULT_NOT_FOUND:
        await update.message.reply_text(f"Order {order_id} does not exist.")
    elif result == payments.RESULT_NOT_PENDING:
        await update.message.reply_text(
            f"Order {order_id} is no longer pending and cannot be cancelled."
        )
    else:
        await update.message.reply_text(
            f"Failed to cancel order {order_id}. Please try again later."
        )


async def refundorder_command(
    update: Update, context: ContextTypes.DEFAULT_TYPE, db: Database
):
    """Handle /refundorder - refund a paid order and claw its credits back.

    For Telegram Stars orders the credits are clawed back first (so money can
    never be refunded while the credits stay with the user) and the Stars are
    then refunded through ``refundStarPayment``. When that call fails the admin
    can retry it with ``/refundorder <order_id> stars`` without touching the
    credits again.
    """
    if await reject_group_command(update):
        return

    if update.effective_user.id != ADMIN_USER_ID:
        await update.message.reply_text("You are not authorized to use this command.")
        return

    if not context.args:
        await update.message.reply_text(
            "Usage: /refundorder <order_id> [stars]\n\n"
            "For Telegram Stars orders the Stars are refunded through Telegram.\n"
            "Use '/refundorder <order_id> stars' to retry a Stars refund that "
            "failed (the credits are not touched again)."
        )
        return

    order_id = context.args[0].strip()
    action = context.args[1].strip().lower() if len(context.args) > 1 else ""

    order = db.get_payment_order(order_id)

    # Retry path: only repeat the Telegram Stars refund of an already
    # refunded order - the credits were removed by the first /refundorder.
    if action in ("stars", "retry"):
        if not order:
            await update.message.reply_text(f"Order {order_id} does not exist.")
            return
        if not payments.is_stars_order(order):
            await update.message.reply_text(
                f"Order {order_id} was not paid with Telegram Stars."
            )
            return
        if order.get("status") != payments.STATUS_REFUNDED:
            await update.message.reply_text(
                f"Order {order_id} is {order.get('status')}, not refunded. "
                f"Use /refundorder {order_id} first."
            )
            return
        if order.get("refunded_at"):
            await update.message.reply_text(
                f"Order {order_id} was already refunded on Telegram "
                f"({order.get('refunded_at')})."
            )
            return

        ok, error = await _refund_stars_payment(context, order)
        if not ok:
            await update.message.reply_text(
                f"⚠️ The Telegram Stars refund for order {order_id} failed: {error}"
            )
            return
        db.mark_payment_order_provider_refunded(order_id)
        await update.message.reply_text(
            f"⭐ Order {order_id}: the Stars were refunded to user {order.get('user_id')}."
        )
        return

    result = db.refund_payment_order(order_id)

    if result == payments.RESULT_GRANTED:
        credits = order.get("credits") if order else "?"
        lines = [
            f"↩️ Order {order_id} refunded.",
            f"{credits} credit(s) were removed again.",
        ]
        user_note = (
            f"↩️ Your payment for order {order_id} was refunded and the "
            f"{credits} credit(s) were removed from your balance."
        )
        if order and payments.is_stars_order(order):
            ok, error = await _refund_stars_payment(context, order)
            if ok:
                db.mark_payment_order_provider_refunded(order_id)
                lines.append("⭐ The Stars were refunded to the user by Telegram.")
            else:
                lines.append(
                    f"⚠️ The Telegram Stars refund failed: {error}\n"
                    f"Retry it with /refundorder {order_id} stars "
                    "(the credits are not touched again)."
                )
                user_note = (
                    f"↩️ Your order {order_id} was cancelled and the {credits} "
                    "credit(s) were removed from your balance. The Telegram Stars "
                    "refund is still being processed."
                )
        elif order:
            provider = str(order.get("provider") or "").lower()
            if provider == payments.PROVIDER_TELEGRAM:
                lines.append(
                    "Refund the money through your payment provider "
                    "(Telegram Payments / @BotFather payout) - the Telegram Bot API "
                    "does not expose fiat refunds."
                )
            else:
                lines.append(
                    "Send the money back manually - this order was settled outside "
                    "Telegram."
                )

        await update.message.reply_text("\n".join(lines))
        if order:
            await _notify_user(context, order.get("user_id"), user_note)
    elif result == payments.RESULT_NOT_FOUND:
        await update.message.reply_text(f"Order {order_id} does not exist.")
    elif result == payments.RESULT_NOT_PENDING:
        await update.message.reply_text(
            f"Order {order_id} is not paid and cannot be refunded."
        )
    elif result == payments.RESULT_INSUFFICIENT:
        await update.message.reply_text(
            f"Order {order_id} cannot be refunded automatically: the user no longer "
            "has the credits. Handle this case manually."
        )
    else:
        await update.message.reply_text(
            f"Failed to refund order {order_id}. Please try again later."
        )


async def paystats_command(
    update: Update, context: ContextTypes.DEFAULT_TYPE, db: Database
):
    """Handle /paystats - show the payment process status and order totals."""
    if await reject_group_command(update):
        return

    if update.effective_user.id != ADMIN_USER_ID:
        await update.message.reply_text("You are not authorized to use this command.")
        return

    status = payments.describe_payment_status(db=db)
    stats = db.get_payment_stats()
    try:
        provider_stats = db.get_payment_stats_by_provider()
    except Exception as e:  # never break /paystats because of the breakdown
        logger.warning("Failed to read the per-provider payment stats: %s", e)
        provider_stats = []

    stars = status["stars"]
    lines = ["💳 Payment process", ""]
    lines.append(
        f"Provider: {status['provider']} | charge currency: {status['charge_currency']} | "
        f"{'ready' if status['ready'] else 'not ready'}"
    )
    if stars["enabled"]:
        lines.append(
            f"Telegram Stars: enabled ({stars['currency']}, no provider token "
            f"required, {stars['per_usd']} stars per {status['currency']})"
        )
    else:
        lines.append(
            f"Telegram Stars: not active ({stars['currency']} invoices are ready - "
            "set PAYMENT_PROVIDER=stars to use them, no provider token required)"
        )
    lines.append(
        f"Telegram Payments token: {'set' if status['token_set'] else 'missing'} | "
        f"manual instructions: {'set' if status['instructions_set'] else 'missing'}"
    )
    lines.append(
        f"Packages: {len(status['packages'])} [{status['packages_source']}]"
    )
    # A status can mix fiat and Stars orders: summing them is meaningless, so
    # the amount is only shown when a single currency is involved.
    currencies = {row["currency"] for row in provider_stats}

    lines.append("")
    lines.append("Orders by status:")
    if not stats:
        lines.append("   (none yet)")
    else:
        for order_status, totals in sorted(stats.items()):
            if len(currencies) == 1:
                amount_text = payments.format_price(totals["amount"], next(iter(currencies)))
            elif len(currencies) > 1:
                amount_text = "mixed currencies"
            else:
                amount_text = payments.format_price(totals["amount"])
            lines.append(
                f"   {order_status}: {totals['count']} order(s), "
                f"{amount_text}, {totals['credits']} credit(s)"
            )
    lines.append("")
    lines.append("Orders by provider:")
    if not provider_stats:
        lines.append("   (none yet)")
    else:
        for row in provider_stats:
            lines.append(
                f"   {row['provider']}/{row['currency']} {row['status']}: "
                f"{row['count']} order(s), "
                f"{payments.format_price(row['amount'], row['currency'])}, "
                f"{row['credits']} credit(s)"
            )
    lines.append("")
    lines.append(
        "Manage packages with /setpackages <json> and /resetpackages.\n"
        "Settle manual payments with /confirmorder <order_id>.\n"
        "Refund with /refundorder <order_id> (Telegram Stars are refunded via Telegram)."
    )
    await update.message.reply_text("\n".join(lines))


async def setpackages_command(
    update: Update, context: ContextTypes.DEFAULT_TYPE, db: Database
):
    """Handle /setpackages - update the credit packages at runtime."""
    if await reject_group_command(update):
        return

    if update.effective_user.id != ADMIN_USER_ID:
        await update.message.reply_text("You are not authorized to use this command.")
        return

    if not context.args:
        await update.message.reply_text(
            "Usage: /setpackages <json>\n\n"
            f"Example: /setpackages {payments.PACKAGES_EXAMPLE}\n\n"
            "Each package needs an id, a name, credits and a price "
            "(price in minor units, e.g. 100 = 1.00).\n"
            f"Optional: a Telegram Stars price per package (\"stars\"). Without it "
            f"the price is derived from PAYMENT_STARS_PER_USD "
            f"({payments.get_stars_per_usd()} stars per {payments.get_currency()})."
        )
        return

    raw = " ".join(context.args)
    try:
        packages = payments.parse_packages(raw)
    except ValueError as e:
        await update.message.reply_text(f"Invalid package list: {e}")
        return

    if not db.set_setting(payments.PACKAGES_SETTING_KEY, json.dumps(packages)):
        await update.message.reply_text(
            "Failed to store the package list. Please try again later."
        )
        return

    await update.message.reply_text(
        f"✅ Packages updated ({len(packages)} package(s)):\n\n"
        f"{payments.describe_packages(packages=packages)}"
    )


async def resetpackages_command(
    update: Update, context: ContextTypes.DEFAULT_TYPE, db: Database
):
    """Handle /resetpackages - remove the runtime package override."""
    if await reject_group_command(update):
        return

    if update.effective_user.id != ADMIN_USER_ID:
        await update.message.reply_text("You are not authorized to use this command.")
        return

    if not db.delete_setting(payments.PACKAGES_SETTING_KEY):
        await update.message.reply_text(
            "Failed to remove the package override. Please try again later."
        )
        return

    packages = payments.get_packages(db=db)
    await update.message.reply_text(
        f"✅ Package override removed ({payments.get_packages_source(db=db)} list active):\n\n"
        f"{payments.describe_packages(packages=packages)}"
    )
