import logging
import os
import re
from pathlib import Path
from urllib.parse import urlsplit

from dotenv import load_dotenv

load_dotenv()

logger = logging.getLogger(__name__)

def _parse_id_list(raw_value):
    if not raw_value:
        return []
    return [part.strip() for part in raw_value.split(",") if part.strip()]

TOKEN = os.getenv("TOKEN")
SOURCE_CHAT_ID = os.getenv("SOURCE_CHAT_ID")
if SOURCE_CHAT_ID is not None:
    SOURCE_CHAT_ID = SOURCE_CHAT_ID.strip()
DESTINATION_CHAT_ID = os.getenv("DESTINATION_CHAT_ID")
if DESTINATION_CHAT_ID is not None:
    DESTINATION_CHAT_ID = DESTINATION_CHAT_ID.strip()
ALLOWED_USER_IDS = _parse_id_list(os.getenv("ALLOWED_USER_IDS"))
ALLOWED_CHAT_IDS = _parse_id_list(os.getenv("ALLOWED_CHAT_IDS"))
FORWARD_DB_PATH = os.getenv("FORWARD_DB_PATH", "forwarding_state.db")
if FORWARD_DB_PATH is not None:
    FORWARD_DB_PATH = FORWARD_DB_PATH.strip()
LOG_FILE = os.getenv("LOG_FILE", "bot.log")
if LOG_FILE is not None:
    LOG_FILE = LOG_FILE.strip()
TELEGRAM_PROXY_URL = os.getenv("TELEGRAM_PROXY_URL", "").strip()

TOKEN_PATTERN = re.compile(r"^\d+:[A-Za-z0-9_-]{20,}$")
USER_ID_PATTERN = re.compile(r"^[1-9]\d*$")
CHAT_ID_PATTERN = re.compile(r"^-?[1-9]\d*$")
USERNAME_PATTERN = re.compile(r"^@[A-Za-z0-9_]{5,32}$")

RUNTIME_CONFIG_ERRORS = []

def _numeric_chat_id(value):
    try:
        return int(str(value).strip())
    except (TypeError, ValueError):
        return None

def _proxy_url_validation_error(proxy_url):
    url_text = str(proxy_url).strip() if proxy_url is not None else ""
    if not url_text:
        return None

    try:
        parsed = urlsplit(url_text)
    except ValueError as exc:
        return f"TELEGRAM_PROXY_URL: invalid URL: {exc}"
    if parsed.scheme not in ("http", "https"):
        return (
            "TELEGRAM_PROXY_URL: expected an http:// or https:// proxy URL"
        )
    if not parsed.hostname:
        return "TELEGRAM_PROXY_URL: proxy host is required"
    try:
        port = parsed.port
    except ValueError:
        return "TELEGRAM_PROXY_URL: invalid proxy port"
    if port is not None and not 1 <= port <= 65535:
        return "TELEGRAM_PROXY_URL: proxy port is out of range"
    return None

def _path_validation_error(path_value, variable_name, allow_memory=False):
    path_text = str(path_value).strip() if path_value is not None else ""
    if not path_text:
        return f"{variable_name}: path must not be empty"

    if allow_memory and path_text == ":memory:":
        return None

    try:
        path = Path(path_text)
        target_exists = path.exists()
        if target_exists and path.is_dir():
            return f"{variable_name}: path points to a directory: {path_text}"

        parent = path.parent
        if not parent.exists():
            return (
                f"{variable_name}: parent directory does not exist: {parent}"
            )
        if not parent.is_dir():
            return (
                f"{variable_name}: parent path is not a directory: {parent}"
            )
        if not os.access(parent, os.W_OK):
            return (
                f"{variable_name}: parent directory is not writable: {parent}"
            )
        if target_exists and not os.access(path, os.W_OK):
            return f"{variable_name}: file is not writable: {path_text}"
    except (OSError, ValueError) as exc:
        return f"{variable_name}: invalid path {path_text!r}: {exc}"

    return None

def validate_configuration():
    errors = []

    if not TOKEN:
        errors.append("TOKEN: required environment variable is not set")
    elif not TOKEN_PATTERN.fullmatch(TOKEN):
        errors.append(
            "TOKEN: invalid format; expected '<numeric_id>:<token>' "
            "with at least 20 characters after ':'"
        )

    source_raw = str(SOURCE_CHAT_ID).strip() if SOURCE_CHAT_ID else ""
    if not source_raw:
        errors.append("SOURCE_CHAT_ID: required environment variable is not set")
    elif not CHAT_ID_PATTERN.fullmatch(source_raw):
        errors.append(
            "SOURCE_CHAT_ID: must be a numeric chat ID (for example -1001234567890)"
        )

    destination_raw = str(DESTINATION_CHAT_ID).strip() if DESTINATION_CHAT_ID else ""
    destination_id = None
    if not destination_raw:
        errors.append(
            "DESTINATION_CHAT_ID: required environment variable is not set"
        )
    elif CHAT_ID_PATTERN.fullmatch(destination_raw):
        destination_id = int(destination_raw)
    elif not USERNAME_PATTERN.fullmatch(destination_raw):
        errors.append(
            "DESTINATION_CHAT_ID: must be a numeric chat ID or an @username"
        )

    if source_raw and destination_id is not None:
        source_id = _numeric_chat_id(source_raw)
        if source_id == destination_id:
            errors.append(
                "SOURCE_CHAT_ID and DESTINATION_CHAT_ID refer to the same chat"
            )

    if not ALLOWED_USER_IDS:
        errors.append(
            "ALLOWED_USER_IDS: must contain at least one numeric Telegram user ID"
        )
    else:
        for user_id in ALLOWED_USER_IDS:
            if not USER_ID_PATTERN.fullmatch(str(user_id).strip()):
                errors.append(
                    f"ALLOWED_USER_IDS: invalid user ID {user_id!r}; "
                    "expected positive numeric IDs separated by commas"
                )

    for chat_id in ALLOWED_CHAT_IDS:
        if not CHAT_ID_PATTERN.fullmatch(str(chat_id).strip()):
            errors.append(
                f"ALLOWED_CHAT_IDS: invalid chat ID {chat_id!r}; "
                "expected numeric IDs separated by commas"
            )

    db_error = _path_validation_error(
        FORWARD_DB_PATH,
        "FORWARD_DB_PATH",
        allow_memory=True,
    )
    if db_error:
        errors.append(db_error)

    log_error = _path_validation_error(LOG_FILE, "LOG_FILE")
    if log_error:
        errors.append(log_error)

    proxy_error = _proxy_url_validation_error(TELEGRAM_PROXY_URL)
    if proxy_error:
        errors.append(proxy_error)

    errors.extend(RUNTIME_CONFIG_ERRORS)
    return list(dict.fromkeys(errors))

def validate_forwarding_config():
    source_raw = (SOURCE_CHAT_ID or "").strip()
    destination_raw = (DESTINATION_CHAT_ID or "").strip()

    if not source_raw:
        raise ValueError("SOURCE_CHAT_ID is not configured")
    if not destination_raw:
        raise ValueError("DESTINATION_CHAT_ID is not configured")

    source_chat_id = _numeric_chat_id(source_raw)
    if source_chat_id is None:
        raise ValueError("SOURCE_CHAT_ID must be a numeric chat ID")

    destination_chat_id = _numeric_chat_id(destination_raw)
    if destination_chat_id is None and not destination_raw.startswith("@"):
        raise ValueError(
            "DESTINATION_CHAT_ID must be a numeric chat ID or an @username"
        )

    if destination_chat_id == source_chat_id:
        raise ValueError(
            "SOURCE_CHAT_ID and DESTINATION_CHAT_ID refer to the same chat; "
            "forwarding would create an infinite loop"
        )

    return source_chat_id, destination_raw, destination_chat_id

async def validate_destination_identity(application):
    source_chat_id, destination_raw, destination_chat_id = validate_forwarding_config()

    if destination_chat_id is not None:
        return

    try:
        destination_chat = await application.bot.get_chat(destination_raw)
    except Exception as exc:
        logger.error(
            "Could not resolve DESTINATION_CHAT_ID %s: %s",
            destination_raw,
            exc,
            exc_info=True,
        )
        raise

    if destination_chat.id == source_chat_id:
        raise ValueError(
            "SOURCE_CHAT_ID and DESTINATION_CHAT_ID refer to the same chat; "
            "forwarding would create an infinite loop"
        )

    logger.info(
        "DESTINATION_CHAT_ID %s resolved to chat %s",
        destination_raw,
        destination_chat.id,
    )
