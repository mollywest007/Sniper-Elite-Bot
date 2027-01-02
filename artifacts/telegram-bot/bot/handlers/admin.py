import re
import secrets
import time
from decimal import Decimal, InvalidOperation
from typing import Any

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.ext import ContextTypes

from ..config import BOT_ADMIN_TELEGRAM_ID
from ..database import (
    UserResetConflictError,
    clear_custom_snipe_minimum,
    create_user_block,
    find_user_ids_by_username,
    get_custom_snipe_minimum,
    get_user_block,
    get_user_block_preview,
    get_user_reset_counts,
    get_user_balance,
    get_smart_sl_stats,
    is_user_blocked,
    list_user_blocks,
    list_custom_snipe_minimums,
    remove_user_block,
    reset_user_account_data,
    set_custom_snipe_minimum,
)
from ..config import MINIMUM_SNIPE_BALANCE_SOL
from ..logger import logger
from ..state import clear_user_state
from ..state import alert_subscribers

_USERNAME_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_]{4,31}$")
_PENDING_RESET_TTL_SECONDS = 300
_PENDING_MINIMUM_TTL_SECONDS = 300
_PENDING_BLOCK_TTL_SECONDS = 300
_MAX_TELEGRAM_ID = 2**63 - 1
_MAX_MINIMUM_SOL = Decimal("999999999.999999999")
_MAX_BLOCK_REASON_LENGTH = 300
_RESET_COUNT_LABELS = (
    ("bot_users", "User records"),
    ("bot_user_settings", "Personal settings rows"),
    ("custom_snipe_minimums", "Custom snipe minimum rows"),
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


def _parse_minimum_sol(raw: str) -> Decimal | None:
    try:
        value = Decimal(raw)
    except (InvalidOperation, ValueError):
        return None
    if (
        not value.is_finite()
        or value <= 0
        or value > _MAX_MINIMUM_SOL
        or value.as_tuple().exponent < -9
    ):
        return None
    return value


async def _resolve_admin_target(
    raw_target: str,
    owner,
) -> tuple[int | None, str | None, str | None]:
    """Return a unique account, display label, or a user-facing lookup error."""
    target_id = parse_target_telegram_id(raw_target)
    if target_id is not None:
        return target_id, f"ID {target_id}", None

    username = normalize_target_username(raw_target)
    if not username:
        return None, None, "Use a username or numeric Telegram ID."
    current_username = (getattr(owner, "username", None) or "").lower()
    if username == current_username:
        matches = [owner.id]
    else:
        matches = await find_user_ids_by_username(username)
    if not matches:
        return None, None, f"No saved account was found for @{username}."
    if len(matches) > 1:
        matched_ids = ", ".join(str(match) for match in matches)
        return (
            None,
            None,
            f"@{username} matches multiple accounts ({matched_ids}). "
            "Use the numeric ID to choose one.",
        )
    return matches[0], f"@{username}", None


def _owner_private_update(update: Update) -> bool:
    user = update.effective_user
    chat = update.effective_chat
    return bool(
        user
        and _is_owner(user.id)
        and (chat is None or getattr(chat, "type", "private") == "private")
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


async def cmd_setmin(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not _owner_private_update(update):
        return
    message = update.effective_message
    if not message:
        return
    if len(context.args or []) != 2:
        await message.reply_text("Usage: /setmin <username or numeric ID> <amount in SOL>")
        return

    target_id, display_target, lookup_error = await _resolve_admin_target(
        context.args[0],
        update.effective_user,
    )
    if lookup_error:
        await message.reply_text(lookup_error)
        return
    minimum = _parse_minimum_sol(context.args[1])
    if minimum is None:
        await message.reply_text(
            "The minimum must be a positive SOL amount with at most 9 decimal places."
        )
        return

    balance = await get_user_balance(target_id)
    current_minimum = await get_custom_snipe_minimum(target_id)
    token = secrets.token_urlsafe(9)
    pending = context.application.bot_data.setdefault("pending_snipe_minimums", {})
    pending[token] = {
        "owner_id": update.effective_user.id,
        "target_id": target_id,
        "display_target": display_target,
        "action": "set",
        "minimum": minimum,
        "balance": Decimal(str(balance)),
        "current_minimum": current_minimum,
        "expires_at": time.monotonic() + _PENDING_MINIMUM_TTL_SECONDS,
    }
    markup = InlineKeyboardMarkup([[
        InlineKeyboardButton("Confirm minimum", callback_data=f"adminmin:confirm:{token}"),
        InlineKeyboardButton("Cancel", callback_data=f"adminmin:cancel:{token}"),
    ]])
    current_text = (
        f"{current_minimum:.9f} SOL"
        if current_minimum is not None
        else f"Global ({MINIMUM_SNIPE_BALANCE_SOL:.4f} SOL)"
    )
    await message.reply_text(
        f"Set custom snipe minimum for {display_target} (ID {target_id})?\n\n"
        f"Current balance: {balance:.9f} SOL\n"
        f"Current minimum: {current_text}\n"
        f"New minimum: {minimum:.9f} SOL",
        reply_markup=markup,
    )


async def cmd_clearmin(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not _owner_private_update(update):
        return
    message = update.effective_message
    if not message:
        return
    if len(context.args or []) != 1:
        await message.reply_text("Usage: /clearmin <username or numeric ID>")
        return

    target_id, display_target, lookup_error = await _resolve_admin_target(
        context.args[0],
        update.effective_user,
    )
    if lookup_error:
        await message.reply_text(lookup_error)
        return

    balance = await get_user_balance(target_id)
    current_minimum = await get_custom_snipe_minimum(target_id)
    token = secrets.token_urlsafe(9)
    pending = context.application.bot_data.setdefault("pending_snipe_minimums", {})
    pending[token] = {
        "owner_id": update.effective_user.id,
        "target_id": target_id,
        "display_target": display_target,
        "action": "clear",
        "minimum": None,
        "balance": Decimal(str(balance)),
        "current_minimum": current_minimum,
        "expires_at": time.monotonic() + _PENDING_MINIMUM_TTL_SECONDS,
    }
    markup = InlineKeyboardMarkup([[
        InlineKeyboardButton("Confirm clear", callback_data=f"adminmin:confirm:{token}"),
        InlineKeyboardButton("Cancel", callback_data=f"adminmin:cancel:{token}"),
    ]])
    current_text = (
        f"{current_minimum:.9f} SOL"
        if current_minimum is not None
        else f"Global ({MINIMUM_SNIPE_BALANCE_SOL:.4f} SOL)"
    )
    await message.reply_text(
        f"Remove the custom snipe minimum for {display_target} (ID {target_id})?\n\n"
        f"Current balance: {balance:.9f} SOL\n"
        f"Current minimum: {current_text}\n"
        f"After clearing: global minimum {MINIMUM_SNIPE_BALANCE_SOL:.4f} SOL",
        reply_markup=markup,
    )


async def cmd_listmin(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not _owner_private_update(update):
        return
    message = update.effective_message
    if not message:
        return
    rows = await list_custom_snipe_minimums()
    if not rows:
        await message.reply_text("No users have a custom snipe minimum.")
        return

    lines = ["Custom snipe minimums (SOL):"]
    for row in rows:
        username = f"@{row['username']} · " if row.get("username") else ""
        lines.append(
            f"{username}ID {row['telegram_user_id']} — "
            f"{row['minimum_balance_sol']:.9f} SOL"
        )
    messages: list[str] = []
    current = ""
    for line in lines:
        if current and len(current) + len(line) + 1 > 3500:
            messages.append(current)
            current = ""
        current = f"{current}\n{line}" if current else line
    if current:
        messages.append(current)
    for part in messages:
        await message.reply_text(part)


async def handle_admin_minimum_callback(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
) -> None:
    query = update.callback_query
    user = update.effective_user
    if not query or not user or not _is_owner(user.id):
        return
    parts = (query.data or "").split(":", 2)
    if len(parts) != 3 or parts[0] != "adminmin":
        return
    action, token = parts[1], parts[2]
    pending = context.application.bot_data.get("pending_snipe_minimums", {})
    change = pending.get(token)
    if not change or change["owner_id"] != user.id:
        return
    if time.monotonic() > change["expires_at"]:
        pending.pop(token, None)
        await query.answer("This confirmation expired. Run the command again.", show_alert=True)
        return
    if action == "cancel":
        pending.pop(token, None)
        await query.answer("No change made.")
        if query.message:
            await query.edit_message_text("Cancelled. No minimum was changed.")
        return
    if action != "confirm":
        return

    pending.pop(token, None)
    try:
        if change["action"] == "set":
            await set_custom_snipe_minimum(change["target_id"], change["minimum"])
            result = (
                f"Custom snipe minimum set to "
                f"{change['minimum']:.9f} SOL for ID {change['target_id']}."
            )
        else:
            await clear_custom_snipe_minimum(change["target_id"])
            result = (
                f"Custom minimum cleared for ID {change['target_id']}. "
                f"The global {MINIMUM_SNIPE_BALANCE_SOL:.4f} SOL minimum now applies."
            )
    except Exception:
        logger.exception("Owner snipe minimum update failed")
        await query.answer("The minimum could not be saved.", show_alert=True)
        if query.message:
            await query.edit_message_text("The minimum could not be saved. No change was confirmed.")
        return

    await query.answer("Minimum updated.")
    if query.message:
        await query.edit_message_text(result)


async def cmd_block(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not _owner_private_update(update):
        return
    message = update.effective_message
    owner = update.effective_user
    if not message or not owner:
        return
    args = context.args or []
    if not args:
        await message.reply_text("Usage: /block <username or numeric ID> [reason]")
        return

    target_id, display_target, lookup_error = await _resolve_admin_target(
        args[0], owner
    )
    if lookup_error:
        await message.reply_text(lookup_error)
        return
    if target_id == owner.id:
        await message.reply_text("You cannot block your own account.")
        return

    reason = " ".join(args[1:]).strip() or None
    if reason and len(reason) > _MAX_BLOCK_REASON_LENGTH:
        await message.reply_text(
            f"The reason must be {_MAX_BLOCK_REASON_LENGTH} characters or fewer."
        )
        return
    if await is_user_blocked(target_id):
        await message.reply_text(f"{display_target} is already blocked.")
        return

    preview = await get_user_block_preview(target_id)
    username = preview.get("username")
    username_text = f"@{username}" if username else "not saved"
    shown_name = f"@{username}" if username else display_target
    token = secrets.token_urlsafe(9)
    pending = context.application.bot_data.setdefault("pending_user_blocks", {})
    pending[token] = {
        "owner_id": owner.id,
        "target_id": target_id,
        "username_at_block": username,
        "display_target": shown_name,
        "reason": reason,
        "expires_at": time.monotonic() + _PENDING_BLOCK_TTL_SECONDS,
    }
    markup = InlineKeyboardMarkup([
        [
            InlineKeyboardButton(
                "Confirm · monitor trades (default)",
                callback_data=f"adminblock:monitor:{token}",
            ),
        ],
        [
            InlineKeyboardButton(
                "Confirm · leave trades alone",
                callback_data=f"adminblock:alone:{token}",
            ),
        ],
        [
            InlineKeyboardButton("Cancel", callback_data=f"adminblock:cancel:{token}"),
        ],
    ])
    balance = Decimal(str(preview["balance_sol"]))
    open_positions = int(preview["open_positions"])
    open_positions_text = (
        f"{open_positions} open position(s)" if open_positions else "no open positions"
    )
    reason_text = reason or "none"
    await message.reply_text(
        f"Block {shown_name}?\n"
        f"Telegram ID: {target_id}\n"
        f"Username: {username_text}\n"
        f"Current balance: {balance:.9f} SOL\n"
        f"Open trades: {open_positions_text}\n"
        f"Reason: {reason_text}\n\n"
        "Choose whether open trades keep being monitored and closed normally, "
        "or are left alone. No account data will be deleted.",
        reply_markup=markup,
    )


async def cmd_unblock(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not _owner_private_update(update):
        return
    message = update.effective_message
    owner = update.effective_user
    if not message or not owner:
        return
    if len(context.args or []) != 1:
        await message.reply_text("Usage: /unblock <username or numeric ID>")
        return

    target_id, display_target, lookup_error = await _resolve_admin_target(
        context.args[0], owner
    )
    if lookup_error:
        await message.reply_text(lookup_error)
        return
    block = await get_user_block(target_id)
    if not block:
        await message.reply_text(f"{display_target} is not blocked.")
        return

    username = block.get("username_at_block")
    shown_name = f"@{username}" if username else display_target
    token = secrets.token_urlsafe(9)
    pending = context.application.bot_data.setdefault("pending_user_blocks", {})
    pending[token] = {
        "owner_id": owner.id,
        "target_id": target_id,
        "display_target": shown_name,
        "action": "unblock",
        "expires_at": time.monotonic() + _PENDING_BLOCK_TTL_SECONDS,
    }
    markup = InlineKeyboardMarkup([[
        InlineKeyboardButton(
            "Confirm unblock",
            callback_data=f"adminblock:unblock:{token}",
        ),
        InlineKeyboardButton(
            "Cancel",
            callback_data=f"adminblock:cancel:{token}",
        ),
    ]])
    reason_text = block.get("reason") or "none"
    await message.reply_text(
        f"Remove the block for {shown_name} (ID {target_id})?\n"
        f"Reason on record: {reason_text}",
        reply_markup=markup,
    )


async def cmd_blocked(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not _owner_private_update(update):
        return
    message = update.effective_message
    if not message:
        return
    rows = await list_user_blocks()
    if not rows:
        await message.reply_text("No users are blocked.")
        return

    lines = ["Blocked users:"]
    for row in rows:
        username = row.get("username_at_block")
        label = f"@{username}" if username else "username not saved"
        blocked_at = row.get("blocked_at")
        date_text = (
            blocked_at.isoformat(timespec="minutes")
            if hasattr(blocked_at, "isoformat")
            else str(blocked_at or "unknown date")
        )
        reason = row.get("reason") or "no reason"
        trade_mode = (
            "open trades monitored"
            if row.get("monitor_open_trades")
            else "open trades left alone"
        )
        lines.append(
            f"{label} · ID {row['telegram_user_id']}\n"
            f"Blocked: {date_text}\nReason: {reason}\nTrades: {trade_mode}"
        )

    chunks: list[str] = []
    current = ""
    for line in lines:
        if current and len(current) + len(line) + 1 > 3500:
            chunks.append(current)
            current = ""
        current = f"{current}\n{line}" if current else line
    if current:
        chunks.append(current)
    for chunk in chunks:
        await message.reply_text(chunk)


async def handle_admin_block_callback(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
) -> None:
    query = update.callback_query
    user = update.effective_user
    if not query or not user or not _owner_private_update(update):
        return
    parts = (query.data or "").split(":", 2)
    if len(parts) != 3 or parts[0] != "adminblock":
        return
    action, token = parts[1], parts[2]
    pending = context.application.bot_data.get("pending_user_blocks", {})
    change = pending.get(token)
    if not change or change["owner_id"] != user.id:
        return
    if time.monotonic() > change["expires_at"]:
        pending.pop(token, None)
        await query.answer("This confirmation expired. Run the command again.", show_alert=True)
        return
    if action == "cancel":
        pending.pop(token, None)
        await query.answer("No change made.")
        if query.message:
            await query.edit_message_text("Cancelled. No block data was changed.")
        return
    if action not in {"monitor", "alone", "unblock"}:
        return

    pending.pop(token, None)
    target_id = change["target_id"]
    try:
        if action == "unblock":
            removed = await remove_user_block(target_id)
            result = (
                f"{change['display_target']} (ID {target_id}) is unblocked."
                if removed
                else f"{change['display_target']} is no longer blocked."
            )
        else:
            monitor_open_trades = action == "monitor"
            inserted = await create_user_block(
                target_id,
                change.get("username_at_block"),
                change.get("reason"),
                monitor_open_trades,
            )
            if inserted:
                # Prevent delivery of personal wallet alerts while access is blocked.
                alert_subscribers.discard(target_id)
                trade_text = (
                    "Open trades will keep being monitored and closed normally."
                    if monitor_open_trades
                    else "Open trades will be left alone while the block remains."
                )
                result = (
                    f"{change['display_target']} (ID {target_id}) is blocked. "
                    f"{trade_text}"
                )
            else:
                result = (
                    f"ID {target_id} was already blocked. "
                    "The existing block was not changed."
                )
    except Exception:
        logger.exception("Owner block-list update failed")
        await query.answer("The block change could not be saved.", show_alert=True)
        if query.message:
            await query.edit_message_text(
                "The block change could not be saved. No account data was changed."
            )
        return

    await query.answer("Block list updated.")
    if query.message:
        await query.edit_message_text(result)


async def cmd_smartsl_stats(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
) -> None:
    if not _owner_private_update(update):
        return
    message = update.effective_message
    if not message:
        return
    stats = await get_smart_sl_stats()
    await message.reply_text(
        "Smart stop-loss outcomes\n\n"
        f"Re-entry-armed stop-outs: {stats['stopouts']}\n"
        f"Confirmed recoveries: {stats['recoveries']}\n"
        f"Further drops (10% below stop-out): {stats['further_drops']}\n"
        f"Currently waiting for recovery: {stats['waiting']}"
    )
