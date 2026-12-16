import sqlite3
import threading
import time

MAX_FORWARD_ATTEMPTS = 4
MAX_PENDING_FORWARDS = 1000
MAX_FINALIZED_FORWARDS = 10000

STATUS_PENDING = "pending"
STATUS_IN_PROGRESS = "in_progress"
STATUS_FORWARDED = "forwarded"
STATUS_FAILED = "failed"
STATUS_UNCERTAIN = "uncertain"

class ForwardingStore:

    def __init__(self, path):
        self.path = path
        self._lock = threading.RLock()
        self._connection = sqlite3.connect(
            path,
            timeout=30,
            check_same_thread=False,
        )
        self._connection.row_factory = sqlite3.Row
        with self._lock:
            with self._connection:
                self._connection.execute("PRAGMA journal_mode=WAL")
                self._connection.execute("PRAGMA synchronous=NORMAL")
                self._connection.execute(
                    """
                    CREATE TABLE IF NOT EXISTS forwarding_queue (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        source_chat_id INTEGER NOT NULL,
                        source_message_id INTEGER NOT NULL,
                        destination_chat_id TEXT NOT NULL,
                        status TEXT NOT NULL,
                        attempts INTEGER NOT NULL DEFAULT 0,
                        next_attempt_at REAL NOT NULL,
                        destination_message_id INTEGER,
                        last_error TEXT,
                        ambiguous INTEGER NOT NULL DEFAULT 0,
                        created_at REAL NOT NULL,
                        updated_at REAL NOT NULL,
                        UNIQUE (source_chat_id, source_message_id, destination_chat_id)
                    )
                    """
                )
                self._connection.execute(
                    """
                    CREATE INDEX IF NOT EXISTS idx_forwarding_queue_pending
                    ON forwarding_queue (status, next_attempt_at)
                    """
                )

    def enqueue(self, source_chat_id, source_message_id, destination_chat_id, now=None):
        now = time.time() if now is None else now
        with self._lock:
            with self._connection:
                existing = self._connection.execute(
                    """
                    SELECT id FROM forwarding_queue
                    WHERE source_chat_id = ?
                      AND source_message_id = ?
                      AND destination_chat_id = ?
                    """,
                    (source_chat_id, source_message_id, destination_chat_id),
                ).fetchone()
                if existing is not None:
                    return False, "exists"

                pending = self._connection.execute(
                    """
                    SELECT COUNT(*) AS count FROM forwarding_queue
                    WHERE status IN (?, ?)
                    """,
                    (STATUS_PENDING, STATUS_IN_PROGRESS),
                ).fetchone()["count"]
                if pending >= MAX_PENDING_FORWARDS:
                    return False, "queue_full"

                self._connection.execute(
                    """
                    INSERT INTO forwarding_queue (
                        source_chat_id, source_message_id, destination_chat_id,
                        status, attempts, next_attempt_at, ambiguous,
                        created_at, updated_at
                    ) VALUES (?, ?, ?, ?, 0, ?, 0, ?, ?)
                    """,
                    (
                        source_chat_id,
                        source_message_id,
                        destination_chat_id,
                        STATUS_PENDING,
                        now,
                        now,
                        now,
                    ),
                )
        return True, None

    def peek_next_pending(self):
        with self._lock:
            row = self._connection.execute(
                """
                SELECT * FROM forwarding_queue
                WHERE status = ?
                ORDER BY next_attempt_at ASC, id ASC
                LIMIT 1
                """,
                (STATUS_PENDING,),
            ).fetchone()
            return dict(row) if row is not None else None

    def claim_next_due(self, now):
        with self._lock:
            with self._connection:
                row = self._connection.execute(
                    """
                    SELECT * FROM forwarding_queue
                    WHERE status = ? AND next_attempt_at <= ?
                    ORDER BY next_attempt_at ASC, id ASC
                    LIMIT 1
                    """,
                    (STATUS_PENDING, now),
                ).fetchone()
                if row is None:
                    return None

                attempts = row["attempts"] + 1
                self._connection.execute(
                    """
                    UPDATE forwarding_queue
                    SET status = ?, attempts = ?, updated_at = ?
                    WHERE id = ? AND status = ?
                    """,
                    (STATUS_IN_PROGRESS, attempts, now, row["id"], STATUS_PENDING),
                )
                claimed = dict(row)
                claimed["status"] = STATUS_IN_PROGRESS
                claimed["attempts"] = attempts
                claimed["updated_at"] = now
                return claimed

    def mark_forwarded(self, row_id, destination_message_id, now):
        with self._lock:
            with self._connection:
                self._connection.execute(
                    """
                    UPDATE forwarding_queue
                    SET status = ?, destination_message_id = ?, last_error = NULL,
                        updated_at = ?
                    WHERE id = ?
                    """,
                    (STATUS_FORWARDED, destination_message_id, now, row_id),
                )
                self._prune_finalized_locked()

    def schedule_retry(
        self,
        row_id,
        next_attempt_at,
        last_error,
        now,
        ambiguous=False,
    ):
        with self._lock:
            with self._connection:
                self._connection.execute(
                    """
                    UPDATE forwarding_queue
                    SET status = ?, next_attempt_at = ?, last_error = ?,
                        ambiguous = CASE WHEN ? THEN 1 ELSE ambiguous END,
                        updated_at = ?
                    WHERE id = ?
                    """,
                    (
                        STATUS_PENDING,
                        next_attempt_at,
                        last_error,
                        1 if ambiguous else 0,
                        now,
                        row_id,
                    ),
                )

    def mark_failed(self, row_id, last_error, now):
        with self._lock:
            with self._connection:
                self._connection.execute(
                    """
                    UPDATE forwarding_queue
                    SET status = ?, last_error = ?, updated_at = ?
                    WHERE id = ?
                    """,
                    (STATUS_FAILED, last_error, now, row_id),
                )
                self._prune_finalized_locked()

    def mark_uncertain(self, row_id, last_error, now):
        with self._lock:
            with self._connection:
                self._connection.execute(
                    """
                    UPDATE forwarding_queue
                    SET status = ?, ambiguous = 1, last_error = ?, updated_at = ?
                    WHERE id = ?
                    """,
                    (STATUS_UNCERTAIN, last_error, now, row_id),
                )
                self._prune_finalized_locked()

    def recover_in_progress(self, now):
        with self._lock:
            with self._connection:
                self._connection.execute(
                    """
                    UPDATE forwarding_queue
                    SET status = CASE
                            WHEN attempts >= ? THEN ?
                            ELSE ?
                        END,
                        next_attempt_at = CASE
                            WHEN attempts < ? THEN ?
                            ELSE next_attempt_at
                        END,
                        ambiguous = 1,
                        last_error = ?,
                        updated_at = ?
                    WHERE status = ?
                    """,
                    (
                        MAX_FORWARD_ATTEMPTS,
                        STATUS_UNCERTAIN,
                        STATUS_PENDING,
                        MAX_FORWARD_ATTEMPTS,
                        now,
                        "Interrupted while in progress; delivery outcome is unknown",
                        now,
                        STATUS_IN_PROGRESS,
                    ),
                )
                self._prune_finalized_locked()

    def _prune_finalized_locked(self):
        finalized = self._connection.execute(
            """
            SELECT COUNT(*) AS count FROM forwarding_queue
            WHERE status IN (?, ?, ?)
            """,
            (STATUS_FORWARDED, STATUS_FAILED, STATUS_UNCERTAIN),
        ).fetchone()["count"]
        excess = finalized - MAX_FINALIZED_FORWARDS
        if excess > 0:
            self._connection.execute(
                """
                DELETE FROM forwarding_queue
                WHERE id IN (
                    SELECT id FROM forwarding_queue
                    WHERE status IN (?, ?, ?)
                    ORDER BY updated_at ASC, id ASC
                    LIMIT ?
                )
                """,
                (
                    STATUS_FORWARDED,
                    STATUS_FAILED,
                    STATUS_UNCERTAIN,
                    excess,
                ),
            )

    def get_row(self, source_chat_id, source_message_id, destination_chat_id):
        with self._lock:
            row = self._connection.execute(
                """
                SELECT * FROM forwarding_queue
                WHERE source_chat_id = ?
                  AND source_message_id = ?
                  AND destination_chat_id = ?
                """,
                (source_chat_id, source_message_id, destination_chat_id),
            ).fetchone()
            return dict(row) if row is not None else None

    def get_forwarded_copies(self, source_chat_id, source_message_id):
        with self._lock:
            rows = self._connection.execute(
                """
                SELECT * FROM forwarding_queue
                WHERE source_chat_id = ?
                  AND source_message_id = ?
                  AND status = ?
                  AND destination_message_id IS NOT NULL
                ORDER BY id ASC
                """,
                (source_chat_id, source_message_id, STATUS_FORWARDED),
            ).fetchall()
            return [dict(row) for row in rows]

    def count(self, status=None):
        with self._lock:
            if status is None:
                row = self._connection.execute(
                    "SELECT COUNT(*) AS count FROM forwarding_queue"
                ).fetchone()
            else:
                row = self._connection.execute(
                    "SELECT COUNT(*) AS count FROM forwarding_queue WHERE status = ?",
                    (status,),
                ).fetchone()
            return row["count"]

    def close(self):
        with self._lock:
            self._connection.close()
