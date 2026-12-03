import asyncio
import time
from telegram import BotCommand, Update
from telegram.error import NetworkError, TelegramError
from telegram.ext import (
    ApplicationHandlerStop,
    Application,
    CommandHandler,
    CallbackQueryHandler,
    MessageHandler,
    TypeHandler,
    filters,
)
from telegram.request import HTTPXRequest
from bot.config import BLOCKED_TELEGRAM_USERNAMES, read_telegram_bot_token
from bot.database import init_pool, close_pool, seed, load_wallet_generated_users
from bot.handlers.commands import cmd_start, cmd_menu, cmd_wallet, cmd_help, cmd_set
from bot.handlers.callbacks import handle_callback
from bot.handlers.messages import handle_message
from bot.handlers.monitors import monitor_wallet, monitor_positions
from bot.update_processor import PerUserUpdateProcessor
from bot.logger import logger

BOT_SHORT_DESCRIPTION = (
    "Best way to trade on Solana. Copy trade any wallet & trade faster + easier "
    "than anyone else!"
)
BOT_PROFILE_DESCRIPTION = (
    "The best onchain tools. Your edge in\n"
    "the arena. Buy, sell and snipe instantly. Exclusive realtime data and\n"
    "automation"
)
_NETWORK_ERROR_LOG_INTERVAL_SECONDS = 60
_last_network_error_log_at = 0.0
TOKEN_RETRY_ATTEMPTS = 20
TOKEN_RETRY_DELAY_SECONDS = 3


class MissingTelegramBotTokenError(RuntimeError):
    """Raised when no Telegram token is present after bounded startup retries."""


def load_telegram_bot_token(
    attempts: int = TOKEN_RETRY_ATTEMPTS,
    retry_delay: int = TOKEN_RETRY_DELAY_SECONDS,
) -> str:
    for attempt in range(1, attempts + 1):
        token = read_telegram_bot_token()
        if token:
            logger.info(
                "SECRET FOUND: Telegram bot token is available (attempt %d/%d)",
                attempt,
                attempts,
            )
            return token

        logger.error(
            "Telegram bot token is unavailable (attempt %d/%d)",
            attempt,
            attempts,
        )
        if attempt < attempts:
            logger.info("Retrying token availability check in %d seconds", retry_delay)
            time.sleep(retry_delay)

    raise MissingTelegramBotTokenError(
        "BOT_TOKEN (or legacy TELEGRAM_BOT_TOKEN) was unavailable after "
        f"{attempts} attempts; add it to this runtime's Replit Secrets"
    )


async def prepare_telegram_polling(bot) -> None:
    logger.info("Clearing Telegram webhook before long polling; queued updates will be kept")
    await bot.delete_webhook(drop_pending_updates=False)
    identity = await bot.get_me()
    username = identity.username or str(identity.id)
    logger.info("getMe OK")
    logger.info("Bot started as @%s", username)


def _report_network_issue(message: str, error: Exception) -> None:
    """Log a transient Telegram outage occasionally while retries continue."""
    global _last_network_error_log_at
    now = time.monotonic()
    if now - _last_network_error_log_at < _NETWORK_ERROR_LOG_INTERVAL_SECONDS:
        return
    _last_network_error_log_at = now
    logger.warning("%s: %s; the bot will keep retrying", message, error)


async def on_error(update: object, context) -> None:
    """Keep polling alive and make handler failures visible in workflow logs."""
    error = context.error
    if isinstance(error, NetworkError):
        _report_network_issue("Telegram polling is temporarily unavailable", error)
        return
    logger.error(
        "Unhandled Telegram update error for %s: %s",
        type(update).__name__,
        error,
        exc_info=(type(error), error, error.__traceback__) if error else None,
    )


async def reject_blocked_user(update: Update, context) -> None:
    """Reject blocked usernames before any bot command or callback can run."""
    user = update.effective_user
    username = (getattr(user, "username", None) or "").lstrip("@").casefold()
    if username not in BLOCKED_TELEGRAM_USERNAMES:
        return

    logger.warning(
        "Rejected blocked Telegram user: username=@%s user_id=%s",
        username,
        getattr(user, "id", "unknown"),
    )
    try:
        if update.callback_query:
            await update.callback_query.answer(
                "You don't have access to this bot.",
                show_alert=True,
            )
        elif update.effective_message:
            await update.effective_message.reply_text(
                "You don't have access to this bot."
            )
    except TelegramError as exc:
        logger.info("Could not send blocked-user notice: %s", exc)
    raise ApplicationHandlerStop


async def _sync_bot_metadata(bot) -> None:
    updates = (
        ("short description", bot.set_my_short_description(BOT_SHORT_DESCRIPTION)),
        ("profile description", bot.set_my_description(BOT_PROFILE_DESCRIPTION)),
        (
            "command list",
            bot.set_my_commands([
                BotCommand("start", "Open the sniper menu"),
                BotCommand("menu", "Return to the main menu"),
                BotCommand("wallet", "View and manage your wallet"),
                BotCommand("set", "Configure buy amount, slippage or fee"),
                BotCommand("help", "Show help and support info"),
            ]),
        ),
    )
    results = await asyncio.gather(
        *(request for _, request in updates),
        return_exceptions=True,
    )
    for (label, _), result in zip(updates, results):
        if isinstance(result, Exception):
            logger.warning("Could not set Telegram %s: %s", label, result)
        else:
            logger.info("Telegram %s updated", label)


async def post_init(app: Application) -> None:
    global _last_network_error_log_at
    _last_network_error_log_at = 0.0
    logger.info("WORKSPACE START: Telegram bot initialization is running")
    from bot.state import wallet_generated
    await prepare_telegram_polling(app.bot)
    await init_pool()
    await seed()
    logger.info("SERVICE CONNECTION ESTABLISHED: database initialization and seed completed")
    persisted = await load_wallet_generated_users()
    wallet_generated.update(persisted)
    app.bot_data["metadata_sync_task"] = asyncio.create_task(
        _sync_bot_metadata(app.bot),
        name="telegram-metadata-sync",
    )
    logger.info(
        "BOT FULLY OPERATIONAL: Telegram API initialized; ready to poll "
        "(%d wallet(s) already generated)",
        len(persisted),
    )
    logger.info("POLLING STARTED: long polling is starting with queued updates preserved")


async def post_shutdown(app: Application) -> None:
    metadata_task = app.bot_data.pop("metadata_sync_task", None)
    if metadata_task and not metadata_task.done():
        metadata_task.cancel()
        await asyncio.gather(metadata_task, return_exceptions=True)
    await close_pool()
    from bot.market import close_http_client as close_market_client
    from bot.solana import close_http_client as close_solana_client
    await close_market_client()
    await close_solana_client()
    logger.debug("Bot shut down")


def build_application(token: str) -> Application:
    app = (
        Application.builder()
        .token(token)
        .request(
            HTTPXRequest(
                connection_pool_size=32,
                connect_timeout=10.0,
                read_timeout=30.0,
                write_timeout=10.0,
                pool_timeout=5.0,
                media_write_timeout=10.0,
            )
        )
        .get_updates_request(
            HTTPXRequest(
                connection_pool_size=2,
                connect_timeout=10.0,
                read_timeout=30.0,
                write_timeout=10.0,
                pool_timeout=5.0,
            )
        )
        .concurrent_updates(PerUserUpdateProcessor(max_concurrent_updates=16))
        .post_init(post_init)
        .post_shutdown(post_shutdown)
        .build()
    )

    app.add_handler(CommandHandler("start",  cmd_start))
    app.add_handler(CommandHandler("menu",   cmd_menu))
    app.add_handler(CommandHandler("wallet", cmd_wallet))
    app.add_handler(CommandHandler("help",   cmd_help))
    app.add_handler(CommandHandler("set",    cmd_set))

    app.add_handler(TypeHandler(Update, reject_blocked_user), group=-1)
    app.add_handler(CallbackQueryHandler(handle_callback))

    app.add_handler(
        MessageHandler(filters.TEXT & ~filters.COMMAND, handle_message)
    )
    app.add_error_handler(on_error)

    jq = app.job_queue
    jq.run_repeating(monitor_wallet, interval=15, first=15)
    jq.run_repeating(monitor_positions, interval=15, first=15)

    return app


def main() -> None:
    logger.info("WORKSPACE START: Telegram bot process started")
    try:
        bot_token = load_telegram_bot_token()
    except MissingTelegramBotTokenError as exc:
        logger.critical("%s", exc)
        raise SystemExit(1) from exc

    retry_delay = 2
    startup_attempt = 0
    while True:
        started_at = time.monotonic()
        startup_attempt += 1
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        try:
            if startup_attempt == 1:
                logger.info("BOT INITIALIZATION STARTED")
            else:
                logger.info("Retrying bot initialization (attempt %d)", startup_attempt)
            app = build_application(bot_token)
            app.run_polling(
                allowed_updates=Update.ALL_TYPES,
                drop_pending_updates=False,
                bootstrap_retries=-1,
                close_loop=False,
            )
            logger.info("Telegram polling stopped cleanly")
            return
        except NetworkError as exc:
            delay = 2 if time.monotonic() - started_at >= 60 else retry_delay
            _report_network_issue(
                f"Telegram API unavailable; next startup retry in {delay}s",
                exc,
            )
        except TelegramError:
            delay = 2 if time.monotonic() - started_at >= 60 else retry_delay
            logger.exception(
                "Telegram API error during startup or polling; reconnecting in %ss",
                delay,
            )
        except Exception:
            delay = 2 if time.monotonic() - started_at >= 60 else retry_delay
            logger.exception(
                "Bot runtime failed; restarting in %ss",
                delay,
            )
        finally:
            if not loop.is_closed():
                loop.close()
            asyncio.set_event_loop(None)

        time.sleep(delay)
        retry_delay = min(delay * 2, 30)

if __name__ == "__main__":
    main()
