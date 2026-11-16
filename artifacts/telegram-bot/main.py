import asyncio
import time
from telegram import BotCommand, Update
from telegram.error import NetworkError
from telegram.ext import (
    Application,
    CommandHandler,
    CallbackQueryHandler,
    MessageHandler,
    filters,
)
from bot.config import TELEGRAM_BOT_TOKEN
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


async def on_error(update: object, context) -> None:
    """Keep polling alive and make handler failures visible in workflow logs."""
    error = context.error
    logger.error(
        "Unhandled Telegram update error for %s: %s",
        type(update).__name__,
        error,
        exc_info=(type(error), error, error.__traceback__) if error else None,
    )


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
    from bot.state import wallet_generated
    await init_pool()
    await seed()
    persisted = await load_wallet_generated_users()
    wallet_generated.update(persisted)
    app.bot_data["metadata_sync_task"] = asyncio.create_task(
        _sync_bot_metadata(app.bot),
        name="telegram-metadata-sync",
    )
    logger.info("Bot initialized — polling started (%d wallet(s) already generated)", len(persisted))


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
    logger.info("Bot shut down")


def build_application() -> Application:
    app = (
        Application.builder()
        .token(TELEGRAM_BOT_TOKEN)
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
    retry_delay = 2
    while True:
        app = build_application()
        try:
            logger.info("Starting Phase Snipe bot...")
            app.run_polling(
                allowed_updates=Update.ALL_TYPES,
                drop_pending_updates=False,
                bootstrap_retries=-1,
            )
            return
        except NetworkError as exc:
            logger.warning(
                "Telegram API connection failed; retrying bot startup in %ss: %s",
                retry_delay,
                exc,
            )
            time.sleep(retry_delay)
            retry_delay = min(retry_delay * 2, 30)

if __name__ == "__main__":
    main()
