import asyncio
from telegram import BotCommand, Update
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
from bot.dispatch import serialize_user_updates
from bot.logger import logger

BOT_ABOUT_TEXT = (
    "The Fastest and Most Advanced On-Chain Trading Bot built to put you in full control."
)
BOT_PROFILE_DESCRIPTION = "Your Ultimate Onchain Trading Experience"


async def on_error(update: object, context) -> None:
    """Keep polling alive and make handler failures visible in workflow logs."""
    error = context.error
    logger.error(
        "Unhandled Telegram update error for %s: %s",
        type(update).__name__,
        error,
        exc_info=(type(error), error, error.__traceback__) if error else None,
    )


async def post_init(app: Application) -> None:
    from bot.state import wallet_generated
    await init_pool()
    await seed()
    persisted = await load_wallet_generated_users()
    wallet_generated.update(persisted)
    try:
        await app.bot.set_my_short_description(BOT_ABOUT_TEXT)
    except Exception as e:
        logger.warning("Could not set short description: %s", e)
    try:
        await app.bot.set_my_description(BOT_PROFILE_DESCRIPTION)
    except Exception as e:
        logger.warning("Could not set bot description: %s", e)
    try:
        await app.bot.set_my_commands([
            BotCommand("start", "Open the sniper menu"),
            BotCommand("menu", "Return to the main menu"),
            BotCommand("wallet", "View and manage your wallet"),
            BotCommand("set", "Configure buy amount, slippage or fee"),
            BotCommand("help", "Show help and support info"),
        ])
    except Exception as e:
        logger.warning("Could not set command list: %s", e)
    logger.info("Bot initialized — polling started (%d wallet(s) already generated)", len(persisted))


async def post_shutdown(app: Application) -> None:
    await close_pool()
    from bot.market import close_http_client as close_market_client
    from bot.solana import close_http_client as close_solana_client
    await close_market_client()
    await close_solana_client()
    logger.info("Bot shut down")


def main() -> None:
    app = (
        Application.builder()
        .token(TELEGRAM_BOT_TOKEN)
        .concurrent_updates(16)
        .post_init(post_init)
        .post_shutdown(post_shutdown)
        .build()
    )

    app.add_handler(CommandHandler("start", serialize_user_updates(cmd_start)))
    app.add_handler(CommandHandler("menu", serialize_user_updates(cmd_menu)))
    app.add_handler(CommandHandler("wallet", serialize_user_updates(cmd_wallet)))
    app.add_handler(CommandHandler("help", serialize_user_updates(cmd_help)))
    app.add_handler(CommandHandler("set", serialize_user_updates(cmd_set)))

    app.add_handler(
        CallbackQueryHandler(
            serialize_user_updates(handle_callback, acknowledge_callback=True)
        )
    )

    app.add_handler(
        MessageHandler(
            filters.TEXT & ~filters.COMMAND,
            serialize_user_updates(handle_message),
        )
    )
    app.add_error_handler(on_error)

    jq = app.job_queue
    jq.run_repeating(monitor_wallet, interval=15, first=15)
    jq.run_repeating(monitor_positions, interval=15, first=15)

    logger.info("Starting Phase Snipe bot...")
    app.run_polling(
        allowed_updates=Update.ALL_TYPES,
        drop_pending_updates=False,
    )


if __name__ == "__main__":
    main()
