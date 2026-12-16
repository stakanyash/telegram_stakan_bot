import logging

from telegram import Update

import config
import diagnostics
from . import handle_exceptions

logger = logging.getLogger(__name__)

def _get_message(update):
    message = getattr(update, "effective_message", None)
    if message is None:
        message = getattr(update, "message", None)
    return message

def _get_user(update):
    message = _get_message(update)
    return getattr(message, "from_user", None)

def _get_chat(update):
    message = _get_message(update)
    return getattr(message, "chat", None)

def _is_allowed_user(update):
    user = _get_user(update)
    return user is not None and str(user.id) in config.ALLOWED_USER_IDS

def _is_allowed_chat(update):
    chat = _get_chat(update)
    return chat is not None and str(chat.id) in config.ALLOWED_CHAT_IDS

def _log_unauthorized(command, update):
    user = _get_user(update)
    username = getattr(user, "username", None)
    user_id = getattr(user, "id", None)
    logger.warning(
        "Command /%s attempted by unauthorized user %s (id=%s)",
        command,
        username,
        user_id,
    )

@handle_exceptions
async def start(update: Update, context) -> None:
    message = _get_message(update)
    if message is None:
        logger.warning("Command /start has no message to reply to")
        return
    await message.reply_text('Приветствую. Данный бот пересылает сообщения из канала @stakanyasher в отдельный чат и не работает в других чатах или каналах.')

@handle_exceptions
async def test(update: Update, context) -> None:
    message = _get_message(update)
    user_id = str(_get_user(update).id) if _get_user(update) else None
    chat_id = str(_get_chat(update).id) if _get_chat(update) else None

    if _is_allowed_user(update) or _is_allowed_chat(update):
        if message is None:
            logger.warning("Command /test has no message to reply to")
            return
        logger.info(f"Command /test received from allowed user/chat {user_id}/{chat_id}")
        await message.reply_text('Спокуха, я живой')
    else:
        _log_unauthorized("test", update)

@handle_exceptions
async def admintest(update: Update, context) -> None:
    if _is_allowed_user(update):
        message = _get_message(update)
        if message is None:
            logger.warning("Command /admintest has no message to reply to")
            return
        user_id = str(_get_user(update).id)
        chat_id = str(_get_chat(update).id) if _get_chat(update) else None
        logger.info(f"Command /admintest received from allowed user {user_id} in chat {chat_id}")
        entries, total = diagnostics.get_diagnostics_snapshot()
        response = diagnostics.format_diagnostics_response()
        if entries:
            logger.info("Diagnostics requested; total errors/warnings: %s", total)
        else:
            logger.info("No errors or warnings reported.")
        await message.reply_text(response)
    else:
        _log_unauthorized("admintest", update)

@handle_exceptions
async def raise_error(update: Update, context) -> None:
    if _is_allowed_user(update):
        user_id = str(_get_user(update).id)
        chat_id = str(_get_chat(update).id) if _get_chat(update) else None
        logger.info(f"Command /raiseerror received from allowed user {user_id} in chat {chat_id}")

        raise Exception("This is a test exception")
    else:
        _log_unauthorized("raiseerror", update)
