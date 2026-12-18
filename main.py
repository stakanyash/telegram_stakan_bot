import logging

import config
import forwarding
import logging_config
from telegram.ext import ApplicationBuilder, CommandHandler, MessageHandler, filters
from handlers import channel, commands

logger = logging.getLogger(__name__)

async def on_startup(application):
    await config.validate_destination_identity(application)
    await forwarding.forwarding_service.start(application.bot)

async def on_shutdown(application):
    await forwarding.forwarding_service.stop()
    forwarding.forwarding_service.store.close()

def main() -> None:
    logging_config.initialize_logging()
    forwarding.initialize_forwarding()

    errors = config.validate_configuration()
    if errors:
        logger.error(
            "Configuration errors:\n%s",
            "\n".join(f"- {error}" for error in errors),
        )
        raise SystemExit(1)

    logger.info("Starting bot...")
    try:
        config.validate_forwarding_config()
    except ValueError as exc:
        logger.error("Configuration error: %s", exc)
        raise SystemExit(1)
    builder = ApplicationBuilder().token(config.TOKEN)
    if config.TELEGRAM_PROXY_URL:
        logger.info("Using the configured Telegram Bot API proxy")
        builder = builder.proxy(config.TELEGRAM_PROXY_URL)
        builder = builder.get_updates_proxy(config.TELEGRAM_PROXY_URL)
    application = (
        builder
        .post_init(on_startup)
        .post_shutdown(on_shutdown)
        .build()
    )

    application.add_handler(CommandHandler("start", commands.start))
    application.add_handler(CommandHandler("test", commands.test))
    application.add_handler(CommandHandler("admintest", commands.admintest))
    application.add_handler(CommandHandler("raiseerror", commands.raise_error))
    application.add_handler(
        MessageHandler(
            filters.ChatType.CHANNEL & filters.UpdateType.CHANNEL_POST,
            channel.forward_message,
        )
    )
    application.add_handler(
        MessageHandler(
            filters.ChatType.CHANNEL & filters.UpdateType.EDITED_CHANNEL_POST,
            channel.edit_channel_post,
        )
    )

    application.run_polling()

if __name__ == "__main__":
    main()
