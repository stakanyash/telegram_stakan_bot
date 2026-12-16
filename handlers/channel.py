import logging

from telegram import Update
from telegram.error import BadRequest, RetryAfter, TelegramError

import config
import forwarding
from forwarding import store as forwarding_store_module
from forwarding.service import _retry_after_seconds
from . import handle_exceptions

logger = logging.getLogger(__name__)

CAPTIONABLE_MEDIA_FIELDS = (
    "animation",
    "audio",
    "document",
    "paid_media",
    "photo",
    "video",
    "video_note",
    "voice",
)

def _has_captionable_media(message):
    return any(
        getattr(message, field, None) is not None
        for field in CAPTIONABLE_MEDIA_FIELDS
    )

def _is_message_not_modified(exc):
    return "message is not modified" in str(exc).lower()

async def _edit_forwarded_copy(
    telegram_bot,
    source_message,
    destination_chat_id,
    destination_message_id,
):
    if source_message.text is not None:
        try:
            await telegram_bot.edit_message_text(
                chat_id=destination_chat_id,
                message_id=destination_message_id,
                text=source_message.text,
                entities=getattr(source_message, "entities", None) or None,
            )
            return "text_updated"
        except RetryAfter as exc:
            logger.warning(
                "Telegram rate limit while editing forwarded message %s in %s: "
                "retry after %.1f s; edit was not retried",
                destination_message_id,
                destination_chat_id,
                _retry_after_seconds(exc),
            )
            return "failed"
        except BadRequest as exc:
            if _is_message_not_modified(exc):
                logger.info(
                    "Forwarded message %s in %s is already up to date",
                    destination_message_id,
                    destination_chat_id,
                )
                return "unchanged"
            logger.warning(
                "Could not edit forwarded text %s in %s: %s",
                destination_message_id,
                destination_chat_id,
                exc,
                exc_info=True,
            )
            return "failed"
        except TelegramError as exc:
            logger.warning(
                "Telegram API error while editing forwarded text %s in %s: %s",
                destination_message_id,
                destination_chat_id,
                exc,
                exc_info=True,
            )
            return "failed"

    if source_message.caption is not None or _has_captionable_media(source_message):
        try:
            await telegram_bot.edit_message_caption(
                chat_id=destination_chat_id,
                message_id=destination_message_id,
                caption=source_message.caption or "",
                caption_entities=(
                    getattr(source_message, "caption_entities", None) or None
                ),
            )
            return "caption_updated"
        except RetryAfter as exc:
            logger.warning(
                "Telegram rate limit while editing forwarded caption %s in %s: "
                "retry after %.1f s; edit was not retried",
                destination_message_id,
                destination_chat_id,
                _retry_after_seconds(exc),
            )
            return "failed"
        except BadRequest as exc:
            if _is_message_not_modified(exc):
                logger.info(
                    "Forwarded message %s in %s is already up to date",
                    destination_message_id,
                    destination_chat_id,
                )
                return "unchanged"
            logger.warning(
                "Could not edit forwarded caption %s in %s: %s",
                destination_message_id,
                destination_chat_id,
                exc,
                exc_info=True,
            )
            return "failed"
        except TelegramError as exc:
            logger.warning(
                "Telegram API error while editing forwarded caption %s in %s: %s",
                destination_message_id,
                destination_chat_id,
                exc,
                exc_info=True,
            )
            return "failed"

    logger.info(
        "Edited source message %s has no editable text or caption",
        getattr(source_message, "message_id", None),
    )
    return "no_editable_content"

@handle_exceptions
async def edit_channel_post(update: Update, context) -> None:
    source_message = getattr(update, "edited_channel_post", None)
    if source_message is None:
        return

    source_chat_id = int(config.SOURCE_CHAT_ID)
    if source_message.chat.id != source_chat_id:
        return

    copies = forwarding.forwarding_store.get_forwarded_copies(
        source_chat_id,
        source_message.message_id,
    )
    if not copies:
        logger.warning(
            "Edited source message %s from chat %s has no forwarded copy; skipping",
            source_message.message_id,
            source_chat_id,
        )
        return

    for copy in copies:
        result = await _edit_forwarded_copy(
            context.bot,
            source_message,
            copy["destination_chat_id"],
            copy["destination_message_id"],
        )
        if result != "failed":
            logger.info(
                "Synchronized edit for source message %s with forwarded message %s "
                "in %s (%s)",
                source_message.message_id,
                copy["destination_message_id"],
                copy["destination_chat_id"],
                result,
            )

@handle_exceptions
async def forward_message(update: Update, context) -> None:
    if not update.channel_post:
        return

    source_chat_id = int(config.SOURCE_CHAT_ID)
    if update.channel_post.chat.id != source_chat_id:
        return

    destination_chat_id = config._numeric_chat_id(config.DESTINATION_CHAT_ID)
    if destination_chat_id == source_chat_id:
        logger.error(
            "Refusing to forward message %s: source and destination are the same chat",
            update.channel_post.message_id,
        )
        return

    message_id = update.channel_post.message_id
    accepted, reason = forwarding.forwarding_service.enqueue(
        source_chat_id,
        message_id,
        config.DESTINATION_CHAT_ID,
    )
    if accepted:
        logger.info(
            "Queued message %s from %s for forwarding to %s",
            message_id,
            source_chat_id,
            config.DESTINATION_CHAT_ID,
        )
    elif reason == "queue_full":
        logger.error(
            "Forwarding queue is full (limit %s pending messages); message %s "
            "from %s was not queued",
            forwarding_store_module.MAX_PENDING_FORWARDS,
            message_id,
            source_chat_id,
        )
    else:
        logger.info(
            "Skipping message %s: it is already queued or forwarded",
            message_id,
        )
