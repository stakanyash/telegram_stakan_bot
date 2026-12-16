import logging

from telegram import Update

logger = logging.getLogger(__name__)

def handle_exceptions(func):
    async def wrapper(update: Update, context):
        try:
            await func(update, context)
        except Exception as e:
            logger.error(f"Exception in command {func.__name__}: {e}")
            raise
    return wrapper
