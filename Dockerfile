# ReminderBot container image. Build: docker build -t reminderbot .
FROM python:3.12-slim

# No .pyc files, and logs appear immediately (no output buffering).
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app

# Install the bot and everything it needs.
COPY pyproject.toml README.md ./
COPY src ./src
RUN pip install .

# Run as an ordinary user, not root: if something goes wrong, it can do less damage.
RUN useradd --create-home --uid 1000 bot
USER bot

# The web server: /health in both modes, and the Telegram webhook in webhook mode.
ENV PORT=8080
EXPOSE 8080

# Docker restarts the container if /health stops answering (database or scheduler down).
HEALTHCHECK --interval=30s --timeout=5s --start-period=30s --retries=3 \
    CMD python -c "import os, urllib.request; urllib.request.urlopen(f'http://127.0.0.1:{os.environ.get(\"PORT\", \"8080\")}/health', timeout=4)"

# Applies database migrations, then runs the bot (see main.py).
CMD ["python", "-m", "reminderbot"]
