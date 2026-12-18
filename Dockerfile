FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PIP_NO_CACHE_DIR=1 \
    FORWARD_DB_PATH=/data/forwarding_state.db \
    LOG_FILE=/data/bot.log

WORKDIR /app

COPY requirements.txt ./
RUN pip install -r requirements.txt

COPY main.py config.py diagnostics.py logging_config.py ./
COPY handlers ./handlers
COPY forwarding ./forwarding

RUN addgroup --system bot \
    && adduser --system --ingroup bot --home /app bot \
    && mkdir -p /data \
    && chown -R bot:bot /app /data

USER bot
VOLUME ["/data"]

CMD ["python", "-u", "main.py"]
