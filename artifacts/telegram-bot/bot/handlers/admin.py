import re
import secrets
import time
from typing import Any

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.ext import ContextTypes

from ..config import BOT_ADMIN_TELEGRAM_ID
from ..database import (
    UserResetConflictError,
    find_user_ids_by_username,
    get_user_reset_counts,
    reset_user_account_data,
)
from ..logger import logger
from ..state import clear_user_state

_USERNAME_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_]{4,31}$")
_PENDING_RESET_TTL_SECONDS = 300
_MAX_TELEGRAM_ID = 2**63 - 1
_RESET_COUNT_LABELS = (
    ("bot_users", "User records"),
    ("bot_accounts", "Account and balance rows"),
    ("bot_transactions", "Deposit/trade ledger rows"),
    ("bot_manual_payouts", "Manual payout rows"),
    ("snipers", "Sniper rows"),
    ("trades", "Trade rows"),
    ("positions", "Position rows"),
    ("copy_trades", "Copy-trade rows"),
    ("dca_setups", "DCA rows"),
    ("limit_orders", "Limit-order rows"),
)


def normalize_target_username(raw: str) -> str | None:
    value = raw.strip().strip("<>").strip()
    value = re.sub(r"^https?://", "", value, flags=re.IGNORECASE)
    if value.lower().startswith("t.me/"):
        value = value[5:]
    value = value.lstrip("@").strip("/")
    if "/" in value or not _USERNAME_RE.fullmatch(value):
        return None
    return value.lower()


def parse_target_telegram_id(raw: str) -> int | None:
    value = raw.strip()
    if not value.isdecimal():
        return None
    try:
        user_id = int(value)
    except ValueError:
        return None
    return user_id if 0 < user_id <= _MAX_TELEGRAM_ID else None


def _is_owner(user_id: int | None) -> bool:
    return (
        BOT_ADMIN_TELEGRAM_ID is not None
        and user_id == BOT_ADMIN_TELEGRAM_ID
    )


def _format_counts(counts: dict[str, int]) -> str:
    return "\n".join(
        f"{label}: {counts.get(key, 0)}"
        for key, label in _RESET_COUNT_LABELS
    )


async def cmd_resetuser(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    user = update.effective_user
    chat = update.effective_chat
    if (
        not user
        or not _is_owner(user.id)
        or (chat and getattr(chat, "type", "private") != "private")
    ):
        return

    raw_target = " ".join(context.args or [])
    message = update.effective_message
    if not message:
        return
    target_id = parse_target_telegram_id(raw_target)
    username = normalize_target_username(raw_target) if target_id is None else None
    if target_id is None and not username:
        await message.reply_text("Usage: /resetuser <username or numeric ID>")
        return

    if target_id is not None:
        display_target = f"ID {target_id}"
    else:
        current_username = (getattr(user, "username", None) or "").lower()
        if username == current_username:
            matches = [user.id]
        else:
            matches = await find_user_ids_by_username(username)
        if not matches:
            await message.reply_text(f"No saved account was found for @{username}.")
            return
        if len(matches) > 1:
            matched_ids = ", ".join(str(match) for match in matches)
            await message.reply_text(
                f"@{username} matches multiple accounts ({matched_ids}). "
                "Use /resetuser <numeric ID> to choose one."
            )
            return
        target_id = matches[0]
        display_target = f"@{username}"

    counts = await get_user_reset_counts(target_id)
    if counts.get("bot_users", 0) != 1 or counts.get("bot_accounts", 0) != 1:
        await message.reply_text(
            f"No saved account with a complete balance record was found for {display_target}."
        )
        return

    token = secrets.token_urlsafe(9)
    pending: dict[str, Any] = context.application.bot_data.setdefault(
        "pending_user_resets", {}
    )
    pending[token] = {
        "owner_id": user.id,
        "target_id": target_id,
        "display_target": display_target,
        "counts": counts,
        "expires_at": time.monotonic() + _PENDING_RESET_TTL_SECONDS,
    }
    keyboard = InlineKeyboardMarkup(
        [[
            InlineKeyboardButton("Confirm reset", callback_data=f"adminreset:confirm:{token}"),
            InlineKeyboardButton("Cancel", callback_data=f"adminreset:cancel:{token}"),
        ]]
    )
    await message.reply_text(
        f"Reset {display_target}?\n\nRows that will be removed:\n{_format_counts(counts)}"
        "\n\nThe shared wallet, global settings, and other users will not be changed.",
        reply_markup=keyboard,
    )


async def handle_admin_reset_callback(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
) -> None:
    query = update.callback_query
    user = update.effective_user
    if not query or not user or not _is_owner(user.id):
        return

    parts = (query.data or "").split(":", 2)
    if len(parts) != 3 or parts[0] != "adminreset":
        return
    action, token = parts[1], parts[2]
    pending: dict[str, Any] = context.application.bot_data.get(
        "pending_user_resets", {}
    )
    reset = pending.get(token)
    if not reset or reset["owner_id"] != user.id:
        return
    if time.monotonic() > reset["expires_at"]:
        pending.pop(token, None)
        await query.answer("This confirmation expired. Run the command again.", show_alert=True)
        return
    if action == "cancel":
        pending.pop(token, None)
        await query.answer("Reset cancelled.")
        if query.message:
            await query.edit_message_text("Reset cancelled. No rows were changed.")
        return
    if action != "confirm":
        return

    pending.pop(token, None)
    try:
        await reset_user_account_data(reset["target_id"], reset["counts"])
    except UserResetConflictError:
        await query.answer("The account changed. No reset was made.", show_alert=True)
        if query.message:
            await query.edit_message_text(
                "No reset was made because the rows changed after the count preview. "
                "Run /resetuser again to review current counts."
            )
        return
    except Exception:
        logger.exception("Confirmed owner reset failed")
        await query.answer("Reset failed; no partial reset was applied.", show_alert=True)
        if query.message:
            await query.edit_message_text(
                "Reset failed. The transaction was rolled back; no partial reset was applied."
            )
        return

    target_id = reset["target_id"]
    clear_user_state(target_id)
    for other_token, other_reset in list(pending.items()):
        if other_reset.get("target_id") == target_id:
            pending.pop(other_token, None)

    await query.answer("Account reset complete.")
    if query.message:
        await query.edit_message_text(
            f"{reset['display_target']} was reset. Their next /start will show the first-time flow."
        )
