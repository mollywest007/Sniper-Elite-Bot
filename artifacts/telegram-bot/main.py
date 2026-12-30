import asyncio
import contextlib
import os
import time
from telegram import BotCommand, BotCommandScopeChat, Update
from telegram.error import Conflict, NetworkError, TelegramError
from telegram.ext import (
    Application,
    CommandHandler,
    CallbackQueryHandler,
    MessageHandler,
    TypeHandler,
    filters,
)
from telegram.request import HTTPXRequest
from bot.config import (
    BLOCKED_TELEGRAM_USERNAMES,
    BOT_ADMIN_TELEGRAM_ID,
    read_telegram_bot_token,
)
from bot.database import (
    init_pool,
    close_pool,
    seed,
    validate_existing_schema,
    load_wallet_generated_users,
    touch_bot_user,
    get_user_ids_pending_username_backfill,
    save_backfilled_telegram_username,
)
from bot.handlers.commands import cmd_start, cmd_menu, cmd_wallet, cmd_help, cmd_set
from bot.handlers.admin import (
    cmd_resetuser,
    cmd_setmin,
    cmd_clearmin,
    cmd_listmin,
    cmd_block,
    cmd_unblock,
    cmd_blocked,
    cmd_smartsl_stats,
    handle_admin_reset_callback,
    handle_admin_minimum_callback,
    handle_admin_block_callback,
)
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
CONFLICT_RETRY_DELAYS_SECONDS = (5, 10, 20, 40, 60)
CONFLICT_TIMEOUT_SECONDS = 10 * 60
CONFLICT_STABLE_RESET_SECONDS = 60
_conflict_started_at: float | None = None
_conflict_retry_number = 0
_conflict_seen_this_attempt = False
_readiness_server: asyncio.Server | None = None


def is_railway_runtime() -> bool:
    return os.environ.get("RAILWAY_RUNTIME") == "1" or bool(
        os.environ.get("RAILWAY_ENVIRONMENT")
    )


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


async def _handle_readiness_connection(
    reader: asyncio.StreamReader,
    writer: asyncio.StreamWriter,
) -> None:
    """Return a small HTTP response for the VM's startup readiness probe."""
    status = "404 Not Found"
    body = b"Not Found\n"
    try:
        request_line = await asyncio.wait_for(reader.readline(), timeout=2)
        parts = request_line.decode("ascii", errors="replace").split()
        if len(parts) >= 2 and parts[0] in {"GET", "HEAD"}:
            path = parts[1].split("?", 1)[0]
            if path == "/":
                status = "200 OK"
                body = b"OK\n"

        # Consume request headers before replying, but don't wait indefinitely.
        for _ in range(50):
            header = await asyncio.wait_for(reader.readline(), timeout=2)
            if header in {b"", b"\r\n", b"\n"}:
                break

        response_body = b"" if parts[:1] == ["HEAD"] else body
        writer.write(
            (
                f"HTTP/1.1 {status}\r\n"
                f"Content-Type: text/plain; charset=utf-8\r\n"
                f"Content-Length: {len(body)}\r\n"
                "Connection: close\r\n\r\n"
            ).encode("ascii")
            + response_body
        )
        await writer.drain()
    except (asyncio.TimeoutError, ConnectionError, OSError):
        pass
    finally:
        writer.close()
        with contextlib.suppress(ConnectionError, OSError):
            await writer.wait_closed()


async def start_readiness_server(port: int | None = None) -> asyncio.Server | None:
    """Bind the VM readiness endpoint on PORT without changing Telegram polling."""
    global _readiness_server
    if _readiness_server is not None and _readiness_server.is_serving():
        return _readiness_server

    configured_port = os.environ.get("PORT") if port is None else str(port)
    if not configured_port:
        if os.environ.get("REPLIT_DEPLOYMENT") or is_railway_runtime():
            raise RuntimeError("PORT is required for the deployment readiness endpoint")
        logger.info("Readiness HTTP server skipped because PORT is not set")
        return None

    try:
        port_number = int(configured_port)
    except ValueError as exc:
        raise RuntimeError("PORT must be a valid TCP port number") from exc
    min_port = 0 if port is not None else 1
    if not min_port <= port_number <= 65535:
        raise RuntimeError("PORT must be between 1 and 65535")

    _readiness_server = await asyncio.start_server(
        _handle_readiness_connection,
        host="0.0.0.0",
        port=port_number,
    )
    actual_port = _readiness_server.sockets[0].getsockname()[1]
    logger.info("Readiness HTTP server listening on 0.0.0.0:%d", actual_port)
    return _readiness_server


async def initialize_runtime_database() -> None:
    await init_pool()
    if is_railway_runtime():
        await validate_existing_schema()
        logger.info("Railway database schema validated without startup DDL")
    else:
        await seed()
        logger.info("Database initialization and seed completed")


async def close_readiness_server() -> None:
    global _readiness_server
    if _readiness_server is None:
        return
    _readiness_server.close()
    await _readiness_server.wait_closed()
    _readiness_server = None
    logger.info("Readiness HTTP server stopped")


def _report_network_issue(message: str, error: Exception) -> None:
    """Log a transient Telegram outage occasionally while retries continue."""
    global _last_network_error_log_at
    now = time.monotonic()
    if now - _last_network_error_log_at < _NETWORK_ERROR_LOG_INTERVAL_SECONDS:
        return
    _last_network_error_log_at = now
    logger.warning("%s: %s; the bot will keep retrying", message, error)


def _record_polling_conflict(application=None) -> None:
    """Record a duplicate-poller conflict and stop this polling session cleanly."""
    global _conflict_started_at, _conflict_seen_this_attempt
    if _conflict_started_at is None:
        _conflict_started_at = time.monotonic()
    _conflict_seen_this_attempt = True
    logger.warning("Another instance is polling, waiting")

    if application is not None and getattr(application, "running", False):
        application.stop_running()


async def _reset_conflict_state_after_stable_polling() -> None:
    """Treat a conflict as recovered after a stable minute without new conflicts."""
    global _conflict_started_at, _conflict_retry_number
    await asyncio.sleep(CONFLICT_STABLE_RESET_SECONDS)
    if _conflict_started_at is not None:
        _conflict_started_at = None
        _conflict_retry_number = 0
        logger.info("Telegram polling conflict cleared after stable polling")


def _wait_after_polling_conflict() -> None:
    """Back off between polling conflicts and stop after ten minutes."""
    global _conflict_started_at, _conflict_retry_number
    now = time.monotonic()
    if _conflict_started_at is None:
        _conflict_started_at = now
    elapsed = now - _conflict_started_at
    if elapsed >= CONFLICT_TIMEOUT_SECONDS:
        logger.critical(
            "Telegram polling conflict lasted more than 10 minutes; exiting so the duplicate "
            "poller can be removed"
        )
        raise SystemExit(75)

    delay_index = min(_conflict_retry_number, len(CONFLICT_RETRY_DELAYS_SECONDS) - 1)
    delay = min(
        CONFLICT_RETRY_DELAYS_SECONDS[delay_index],
        CONFLICT_TIMEOUT_SECONDS - elapsed,
    )
    logger.warning(
        "Another instance is polling, waiting %ss (conflict duration %.0f/600s)",
        int(delay),
        elapsed,
    )
    time.sleep(delay)
    _conflict_retry_number += 1


async def on_error(update: object, context) -> None:
    """Keep polling alive and make handler failures visible in workflow logs."""
    error = context.error
    if isinstance(error, Conflict):
        _record_polling_conflict(getattr(context, "application", None))
        return
    if isinstance(error, NetworkError):
        _report_network_issue("Telegram polling is temporarily unavailable", error)
        return
    logger.error(
        "Unhandled Telegram update error for %s: %s",
        type(update).__name__,
        error,
        exc_info=(type(error), error, error.__traceback__) if error else None,
    )


async def _sync_bot_metadata(bot) -> None:
    user_commands = [
        BotCommand("start", "Open the sniper menu"),
        BotCommand("menu", "Return to the main menu"),
        BotCommand("wallet", "View and manage your wallet"),
        BotCommand("set", "Configure buy amount, slippage or fee"),
        BotCommand("help", "Show help and support info"),
    ]
    updates = (
        ("short description", bot.set_my_short_description(BOT_SHORT_DESCRIPTION)),
        ("profile description", bot.set_my_description(BOT_PROFILE_DESCRIPTION)),
        (
            "command list",
            bot.set_my_commands(user_commands),
        ),
    )
    if BOT_ADMIN_TELEGRAM_ID is not None:
        updates += (
            (
                "owner command list",
                bot.set_my_commands(
                    [
                        *user_commands,
                        BotCommand("resetuser", "Reset one user's account data"),
                        BotCommand("setmin", "Set a user's snipe minimum"),
                        BotCommand("clearmin", "Clear a user's snipe minimum"),
                        BotCommand("listmin", "List custom snipe minimums"),
                        BotCommand("block", "Block a user from the bot"),
                        BotCommand("unblock", "Restore a user's bot access"),
                        BotCommand("blocked", "List blocked users"),
                        BotCommand("smartsl_stats", "Show smart SL outcomes"),
                    ],
                    scope=BotCommandScopeChat(chat_id=BOT_ADMIN_TELEGRAM_ID),
                ),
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


async def record_telegram_identity(update: Update, _context) -> None:
    user = update.effective_user
    if not user:
        return
    username = getattr(user, "username", None)
    if username and username.lower() in BLOCKED_TELEGRAM_USERNAMES:
        return
    try:
        await touch_bot_user(user.id, username)
    except Exception as exc:
        logger.warning("Could not save Telegram user identity: %s", exc)


async def backfill_telegram_usernames(bot) -> tuple[int, int]:
    user_ids = await get_user_ids_pending_username_backfill()
    if not user_ids:
        logger.info("Telegram username backfill is already complete")
        return 0, 0

    semaphore = asyncio.Semaphore(5)

    async def backfill_one(user_id: int) -> bool:
        async with semaphore:
            try:
                chat = await bot.get_chat(chat_id=user_id)
            except TelegramError:
                return False
            await save_backfilled_telegram_username(
                user_id,
                getattr(chat, "username", None),
            )
            return True

    logger.info("Starting Telegram username backfill for %d saved users", len(user_ids))
    results = await asyncio.gather(*(backfill_one(user_id) for user_id in user_ids))
    saved = sum(results)
    skipped = len(results) - saved
    logger.info(
        "Telegram username backfill finished: saved=%d skipped=%d",
        saved,
        skipped,
    )
    return saved, skipped


async def post_init(app: Application) -> None:
    global _last_network_error_log_at
    _last_network_error_log_at = 0.0
    runtime = (
        "RAILWAY"
        if is_railway_runtime()
        else "DEPLOYMENT"
        if os.environ.get("REPLIT_DEPLOYMENT")
        else "WORKSPACE"
    )
    logger.info("%s START: Telegram bot initialization is running", runtime)
    from bot.state import wallet_generated
    await start_readiness_server()
    await prepare_telegram_polling(app.bot)
    await initialize_runtime_database()
    logger.info("SERVICE CONNECTION ESTABLISHED: database connection is ready")
    if os.environ.get("REPLIT_DEPLOYMENT"):
        await backfill_telegram_usernames(app.bot)
    persisted = await load_wallet_generated_users()
    wallet_generated.update(persisted)
    app.bot_data["metadata_sync_task"] = asyncio.create_task(
        _sync_bot_metadata(app.bot),
        name="telegram-metadata-sync",
    )
    app.bot_data["conflict_reset_task"] = asyncio.create_task(
        _reset_conflict_state_after_stable_polling(),
        name="telegram-conflict-reset",
    )
    logger.info(
        "BOT FULLY OPERATIONAL: Telegram API initialized; ready to poll "
        "(%d wallet(s) already generated)",
        len(persisted),
    )
    logger.info("POLLING STARTED: long polling is starting with queued updates preserved")


async def post_shutdown(app: Application) -> None:
    await close_readiness_server()
    metadata_task = app.bot_data.pop("metadata_sync_task", None)
    if metadata_task and not metadata_task.done():
        metadata_task.cancel()
        await asyncio.gather(metadata_task, return_exceptions=True)
    conflict_reset_task = app.bot_data.pop("conflict_reset_task", None)
    if conflict_reset_task and not conflict_reset_task.done():
        conflict_reset_task.cancel()
        await asyncio.gather(conflict_reset_task, return_exceptions=True)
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
    app.add_handler(CommandHandler("resetuser", cmd_resetuser))
    app.add_handler(CommandHandler("setmin", cmd_setmin))
    app.add_handler(CommandHandler("clearmin", cmd_clearmin))
    app.add_handler(CommandHandler("listmin", cmd_listmin))
    app.add_handler(CommandHandler("block", cmd_block))
    app.add_handler(CommandHandler("unblock", cmd_unblock))
    app.add_handler(CommandHandler("blocked", cmd_blocked))
    app.add_handler(CommandHandler("smartsl_stats", cmd_smartsl_stats))

    app.add_handler(TypeHandler(Update, record_telegram_identity), group=-2)
    app.add_handler(
        CallbackQueryHandler(handle_admin_reset_callback, pattern=r"^adminreset:"),
    )
    app.add_handler(
        CallbackQueryHandler(handle_admin_minimum_callback, pattern=r"^adminmin:"),
    )
    app.add_handler(
        CallbackQueryHandler(handle_admin_block_callback, pattern=r"^adminblock:"),
    )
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
    global _conflict_seen_this_attempt
    runtime = (
        "RAILWAY"
        if is_railway_runtime()
        else "DEPLOYMENT"
        if os.environ.get("REPLIT_DEPLOYMENT")
        else "WORKSPACE"
    )
    logger.info("%s START: Telegram bot process started", runtime)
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
        _conflict_seen_this_attempt = False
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
                bootstrap_retries=0,
                close_loop=False,
            )
            if _conflict_seen_this_attempt:
                _wait_after_polling_conflict()
                continue
            logger.info("Telegram polling stopped cleanly")
            return
        except Conflict:
            _record_polling_conflict()
            _wait_after_polling_conflict()
            continue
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
