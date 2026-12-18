import logging
import threading
from collections import deque

MAX_DIAGNOSTICS = 200
MAX_DIAGNOSTICS_MESSAGE_LENGTH = 4000

errors_and_warnings = deque(maxlen=MAX_DIAGNOSTICS)
errors_and_warnings_total = 0
_diagnostics_lock = threading.Lock()

class CustomHandler(logging.Handler):
    def emit(self, record):
        global errors_and_warnings_total

        if record.levelno < logging.WARNING:
            return

        try:
            formatted = self.format(record)
            with _diagnostics_lock:
                errors_and_warnings.append(formatted)
                errors_and_warnings_total += 1
        except Exception:
            self.handleError(record)

def get_diagnostics_snapshot():
    with _diagnostics_lock:
        return list(errors_and_warnings), errors_and_warnings_total

def format_diagnostics_response(max_length=MAX_DIAGNOSTICS_MESSAGE_LENGTH):
    entries, total = get_diagnostics_snapshot()
    if not entries:
        return "За сессию работы бота не было ошибок или предупреждений"

    header = f"Ошибок и предупреждений за сессию: {total}."
    
    reserve = 120
    budget = max_length - len(header) - 1 - reserve
    selected = []

    for entry in reversed(entries):
        if len(entry) + 1 > budget:
            break
        selected.append(entry)
        budget -= len(entry) + 1

    selected.reverse()

    if not selected:
        available = max(0, max_length - len(header) - 1 - reserve)
        newest = entries[-1]
        selected = [newest[:available] + ("…" if len(newest) > available else "")]

    footer = ""
    if len(selected) != total:
        footer = f"\n... Показаны последние {len(selected)} из {total} записей."

    response = header + "\n" + "\n".join(selected) + footer
    if len(response) > max_length:
        response = response[: max_length - 1] + "…"
    return response
