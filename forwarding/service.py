import asyncio
import logging
import time
from datetime import timedelta

from telegram.error import BadRequest, NetworkError, RetryAfter, TelegramError

from . import store as store_module

logger = logging.getLogger(__name__)

FORWARD_RETRY_BASE_DELAY = 1.0
FORWARD_RETRY_MAX_DELAY = 30.0

def _retry_after_seconds(exc):
    retry_after = exc.retry_after
    if isinstance(retry_after, timedelta):
        return max(0.0, retry_after.total_seconds())
    return max(0.0, float(retry_after))

def _network_retry_delay(attempt):
    return min(
        FORWARD_RETRY_BASE_DELAY * (2 ** (attempt - 1)),
        FORWARD_RETRY_MAX_DELAY,
    )

def _error_text(exc):
    return (str(exc) or exc.__class__.__name__)[:2000]

async def _try_forward_once(
    telegram_bot, source_chat_id, destination_chat_id, message_id
):
    try:
        sent_message = await telegram_bot.forward_message(
            chat_id=destination_chat_id,
            from_chat_id=source_chat_id,
            message_id=message_id,
        )
        return "success", sent_message
    except RetryAfter as exc:
        return "retry_after", (_retry_after_seconds(exc), exc)
    except BadRequest as exc:

        return "permanent", exc
    except NetworkError as exc:
        return "ambiguous", exc
    except TelegramError as exc:
        return "permanent", exc

class ForwardingService:

    def __init__(self, store, telegram_bot=None):
        self.store = store
        self._bot = telegram_bot
        self._task = None
        self._stopping = False
        self._wake_event = asyncio.Event()

    def enqueue(self, source_chat_id, message_id, destination_chat_id):
        accepted, reason = self.store.enqueue(
            source_chat_id,
            message_id,
            destination_chat_id,
        )
        if accepted:
            self._wake_event.set()
        return accepted, reason

    async def start(self, telegram_bot):
        if self._task is not None and not self._task.done():
            return
        self._bot = telegram_bot
        self._stopping = False
        self._wake_event = asyncio.Event()
        self.store.recover_in_progress(time.time())
        self._task = asyncio.create_task(
            self._worker(),
            name="forwarding-worker",
        )

    async def stop(self):
        self._stopping = True
        self._wake_event.set()
        task = self._task
        self._task = None
        if task is not None:
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass

    async def _worker(self):
        while not self._stopping:
            try:
                self._wake_event.clear()
                next_row = self.store.peek_next_pending()
                if next_row is None:
                    await self._wake_event.wait()
                    continue

                delay = next_row["next_attempt_at"] - time.time()
                if delay > 0:
                    try:
                        await asyncio.wait_for(self._wake_event.wait(), timeout=delay)
                    except asyncio.TimeoutError:
                        pass
                    continue

                await self.process_next_due()
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("Unexpected error in forwarding worker")
                await asyncio.sleep(1.0)

    async def process_next_due(self, now=None):
        if self._bot is None:
            return False
        now = time.time() if now is None else now
        row = self.store.claim_next_due(now)
        if row is None:
            return False
        await self._process(row, now)
        return True

    async def _process(self, row, now):
        message_id = row["source_message_id"]
        try:
            outcome, value = await _try_forward_once(
                self._bot,
                row["source_chat_id"],
                row["destination_chat_id"],
                message_id,
            )
        except Exception as exc:

            outcome, value = "ambiguous", exc

        attempts = row["attempts"]
        destination = row["destination_chat_id"]

        if outcome == "success":
            destination_message_id = getattr(value, "message_id", None)
            self.store.mark_forwarded(row["id"], destination_message_id, now)
            if row["ambiguous"]:
                logger.warning(
                    "Message %s was forwarded after an ambiguous earlier attempt; "
                    "duplicate delivery is possible",
                    message_id,
                )
            else:
                logger.info(
                    "Forwarded message %s from %s to %s",
                    message_id,
                    row["source_chat_id"],
                    destination,
                )
            return

        if outcome == "retry_after":
            delay, exc = value
            if attempts >= store_module.MAX_FORWARD_ATTEMPTS:
                if row["ambiguous"]:
                    self.store.mark_uncertain(row["id"], _error_text(exc), now)
                else:
                    self.store.mark_failed(row["id"], _error_text(exc), now)
                logger.error(
                    "Giving up on message %s after %s attempts: Telegram rate limit "
                    "did not clear",
                    message_id,
                    attempts,
                )
            else:
                next_attempt_at = now + delay
                self.store.schedule_retry(
                    row["id"],
                    next_attempt_at,
                    _error_text(exc),
                    now,
                )
                logger.warning(
                    "Telegram rate limit while forwarding message %s; retry "
                    "scheduled in %.1f s (attempt %s/%s)",
                    message_id,
                    delay,
                    attempts,
                    store_module.MAX_FORWARD_ATTEMPTS,
                )
            return

        if outcome == "ambiguous":
            exc = value
            if attempts >= store_module.MAX_FORWARD_ATTEMPTS:
                self.store.mark_uncertain(row["id"], _error_text(exc), now)
                logger.error(
                    "Delivery outcome for message %s is unknown after %s attempts; "
                    "stored as uncertain",
                    message_id,
                    attempts,
                )
            else:
                delay = _network_retry_delay(attempts)
                self.store.schedule_retry(
                    row["id"],
                    now + delay,
                    _error_text(exc),
                    now,
                    ambiguous=True,
                )
                logger.warning(
                    "Ambiguous Telegram API error while forwarding message %s: %s; "
                    "retry scheduled in %.1f s (attempt %s/%s)",
                    message_id,
                    exc,
                    delay,
                    attempts,
                    store_module.MAX_FORWARD_ATTEMPTS,
                )
            return

        exc = value
        if row["ambiguous"]:
            self.store.mark_uncertain(row["id"], _error_text(exc), now)
        else:
            self.store.mark_failed(row["id"], _error_text(exc), now)
        logger.error(
            "Telegram rejected forwarding message %s permanently: %s",
            message_id,
            exc,
        )
