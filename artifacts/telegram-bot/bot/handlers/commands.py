import asyncio

from telegram import Update
from telegram.ext import ContextTypes
from telegram.constants import ParseMode

from ..database import (
    get_wallet_valuation,
    update_user_settings,
    touch_bot_user,
)
from ..dashboard import send_dashboard
from ..keyboards import kb_back, kb_wallet, kb_wallet_setup
from ..screens import screen_wallet, screen_wallet_setup
from ..state import (
    registered_users, wallet_generated, is_rate_limited, remember_active_screen,
)
from ..logger import logger


async def _reply(update: Update, user_id: int, text: str, **kwargs) -> None:
    sent = await update.message.reply_text(text, **kwargs)
    remember_active_screen(user_id, sent)


async def cmd_start(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    user = update.effective_user
    if not user:
        return
    registered_users.add(user.id)
    wallet_value = None
    if user.id in wallet_generated:
        _, valuation = await asyncio.gather(
            touch_bot_user(user.id, getattr(user, "username", None)),
            get_wallet_valuation(
                user.id,
                ensure_user=False,
                summary_only=True,
            ),
        )
        wallet_value = valuation["total_value"]
    else:
        await touch_bot_user(user.id, getattr(user, "username", None))
    await send_dashboard(update.message, user.id, wallet_value, force_media=True)
    logger.info("User %s started bot", user.id)


async def cmd_menu(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    user = update.effective_user
    if not user:
        return
    registered_users.add(user.id)
    if is_rate_limited(user.id):
        return
    wallet_value = None
    if user.id in wallet_generated:
        _, valuation = await asyncio.gather(
            touch_bot_user(user.id, getattr(user, "username", None)),
            get_wallet_valuation(
                user.id,
                ensure_user=False,
                summary_only=True,
            ),
        )
        wallet_value = valuation["total_value"]
    else:
        await touch_bot_user(user.id, getattr(user, "username", None))
    await send_dashboard(update.message, user.id, wallet_value, force_media=True)


async def cmd_wallet(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    user = update.effective_user
    if not user:
        return
    registered_users.add(user.id)
    if is_rate_limited(user.id):
        return
    if user.id not in wallet_generated:
        await touch_bot_user(user.id, getattr(user, "username", None))
        await _reply(
            update,
            user.id,
            screen_wallet_setup(),
            parse_mode=ParseMode.MARKDOWN,
            reply_markup=kb_wallet_setup(),
        )
        return
    _, valuation = await asyncio.gather(
        touch_bot_user(user.id, getattr(user, "username", None)),
        get_wallet_valuation(
            user.id,
            ensure_user=False,
            summary_only=True,
        ),
    )
    await _reply(
        update,
        user.id,
        screen_wallet(
            valuation["cash_balance"],
            valuation["positions_value"],
            valuation["unrealized_pnl"],
            wallet_ready=True,
        ),
        parse_mode=ParseMode.MARKDOWN,
        reply_markup=kb_wallet(),
    )


async def cmd_help(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    user = update.effective_user
    if not user:
        return
    if is_rate_limited(user.id):
        return
    text = (
        "❓ *Help*\n\n"
        "`/start`   Main menu\n"
        "`/wallet`  Set up or view your wallet\n"
        "`/menu`    Return to menu\n"
        "`/help`    This message\n\n"
        "*Quick Start*\n"
        "1. Open Sniper Panel — set your config\n"
        "2. Paste a CA — review the token and tap Buy Now\n\n"
        "*Commands*\n"
        "`/set buy_amount 0.5`\n"
        "`/set slippage 10`\n"
        "`/set fee auto|low|medium|high`\n\n"
        "*Supported DEXs*\n"
        "[Raydium](https://raydium.io)\n"
        "[Jupiter](https://jup.ag)\n"
        "[Pump fun](https://pump.fun)\n\n"
        "*Support*\n"
        "Contact  t.me/aliymolly"
    )
    await _reply(
        update,
        user.id,
        text,
        parse_mode=ParseMode.MARKDOWN,
        reply_markup=kb_back("menu:home", "◀ Main Menu"),
    )


async def cmd_set(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    user = update.effective_user
    if not user:
        return
    if is_rate_limited(user.id):
        return
    args = ctx.args or []
    if len(args) < 2:
        await _reply(
            update,
            user.id,
            "Usage:\n`/set buy_amount 0.5`\n`/set slippage 10`\n`/set fee auto|low|medium|high`",
            parse_mode=ParseMode.MARKDOWN,
        )
        return

    key = args[0].lower()
    val = args[1]
    try:
        if key == "buy_amount":
            amount = float(val)
            if amount <= 0:
                raise ValueError
            await update_user_settings(
                user.id, default_buy_amount_sol=f"{amount:.9f}"
            )
            await _reply(update, user.id, f"Buy amount set to `{amount:.4f} SOL`", parse_mode=ParseMode.MARKDOWN)
        elif key == "slippage":
            pct = float(val)
            if pct <= 0 or pct > 100:
                raise ValueError
            await update_user_settings(
                user.id, default_slippage_percent=f"{pct:.2f}"
            )
            await _reply(update, user.id, f"Slippage set to `{pct:.1f}%`", parse_mode=ParseMode.MARKDOWN)
        elif key == "fee":
            if val not in ("auto", "low", "medium", "high"):
                raise ValueError
            await update_user_settings(user.id, default_priority_fee=val)
            await _reply(update, user.id, f"Priority fee set to `{val}`", parse_mode=ParseMode.MARKDOWN)
        else:
            await _reply(
                update,
                user.id,
                "Unknown key. Use `buy_amount`, `slippage`, or `fee`.",
                parse_mode=ParseMode.MARKDOWN,
            )
    except (ValueError, TypeError):
        await _reply(update, user.id, "Invalid value.", parse_mode=ParseMode.MARKDOWN)
