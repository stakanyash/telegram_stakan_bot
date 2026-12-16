import sqlite3

import config

from .service import ForwardingService
from .store import ForwardingStore

forwarding_store = None
forwarding_service = None

def initialize_forwarding():
    global forwarding_store, forwarding_service

    if forwarding_store is not None and forwarding_service is not None:
        return

    database_path_error = config._path_validation_error(
        config.FORWARD_DB_PATH,
        "FORWARD_DB_PATH",
        allow_memory=True,
    )
    runtime_database_path = (
        config.FORWARD_DB_PATH if database_path_error is None else ":memory:"
    )
    try:
        forwarding_store = ForwardingStore(runtime_database_path)
    except (OSError, sqlite3.Error) as exc:
        config.RUNTIME_CONFIG_ERRORS.append(
            f"FORWARD_DB_PATH: cannot open SQLite database "
            f"{config.FORWARD_DB_PATH!r}: {exc}"
        )
        forwarding_store = ForwardingStore(":memory:")
    forwarding_service = ForwardingService(forwarding_store)

__all__ = [
    "ForwardingService",
    "ForwardingStore",
    "forwarding_service",
    "forwarding_store",
    "initialize_forwarding",
]
