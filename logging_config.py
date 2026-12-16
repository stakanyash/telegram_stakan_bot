import logging
import threading
from logging.handlers import RotatingFileHandler

import config
from diagnostics import CustomHandler

LOG_FORMAT = "%(asctime)s - %(name)s - %(levelname)s - %(message)s"
LOG_MAX_BYTES = 5 * 1024 * 1024
LOG_BACKUP_COUNT = 5

logger = logging.getLogger(__name__)

_logging_lock = threading.Lock()
diagnostics_handler = None

def configure_logging(log_file=None, max_bytes=None, backup_count=None):
    global diagnostics_handler

    log_file = config.LOG_FILE if log_file is None else log_file
    max_bytes = LOG_MAX_BYTES if max_bytes is None else max_bytes
    backup_count = LOG_BACKUP_COUNT if backup_count is None else backup_count

    file_error = None
    with _logging_lock:
        root_logger = logging.getLogger()
        root_logger.setLevel(logging.INFO)

        for handler in list(root_logger.handlers):
            if getattr(handler, "_bot_managed_handler", False):
                root_logger.removeHandler(handler)
                handler.close()

        formatter = logging.Formatter(LOG_FORMAT)
        file_handler = None
        try:
            file_handler = RotatingFileHandler(
                log_file,
                maxBytes=max_bytes,
                backupCount=backup_count,
                encoding="utf-8",
            )
            file_handler.setFormatter(formatter)
        except OSError as exc:
            file_error = f"LOG_FILE: cannot open log file {log_file!r}: {exc}"

        stream_handler = logging.StreamHandler()
        stream_handler.setFormatter(formatter)

        diagnostics = CustomHandler()
        diagnostics.setFormatter(
            logging.Formatter("%(asctime)s - %(levelname)s - %(name)s - %(message)s")
        )

        handlers = []
        if file_handler is not None:
            handlers.append(file_handler)
        handlers.extend([stream_handler, diagnostics])

        for handler in handlers:
            setattr(handler, "_bot_managed_handler", True)
            root_logger.addHandler(handler)

        diagnostics_handler = diagnostics

    if file_error:
        logger.error(file_error)
    return file_error

def initialize_logging():
    error = configure_logging()
    if error and config._path_validation_error(config.LOG_FILE, "LOG_FILE") is None:
        config.RUNTIME_CONFIG_ERRORS.append(error)
    return error
