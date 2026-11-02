# syntax=docker/dockerfile:1
FROM python:3.11-slim-bookworm

LABEL org.opencontainers.image.title="Deal Hunter Bot"
LABEL org.opencontainers.image.description="Production Telegram deal automation bot with Waitress and SQLite outbox"
LABEL org.opencontainers.image.version="3.1"

# System packages: fonts-noto-core for rupee symbol ₹ and clean typography, plus Chromium dependencies
RUN apt-get update && apt-get install -y --no-install-recommends \
    fonts-noto-core \
    ca-certificates \
    curl \
    libnss3 libnspr4 libatk1.0-0 libatk-bridge2.0-0 \
    libcups2 libdrm2 libdbus-1-3 libxkbcommon0 \
    libxcomposite1 libxdamage1 libxfixes3 libxrandr2 \
    libgbm1 libpango1.0-0 libcairo2 libasound2 \
    && rm -rf /var/lib/apt/lists/*

# Fixed non-root UID/GID 10001
RUN groupadd -g 10001 dealhunter && \
    useradd -u 10001 -g dealhunter -d /home/dealhunter -m -s /bin/bash dealhunter

# Configure shared Playwright browser directory
ENV PLAYWRIGHT_BROWSERS_PATH=/ms-playwright
RUN mkdir -p /ms-playwright && chown -R dealhunter:dealhunter /ms-playwright

WORKDIR /app

# Install Python dependencies first for efficient layer caching
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Install Playwright Chromium browser
RUN playwright install chromium

# Persistent data directory owned by non-root user
RUN mkdir -p /var/lib/deal-hunter && chown -R dealhunter:dealhunter /var/lib/deal-hunter
VOLUME /var/lib/deal-hunter

# Copy application source
COPY . /app
RUN chown -R dealhunter:dealhunter /app

# Switch to non-root execution
USER 10001:10001

ENV APP_ENV=production \
    TZ=Asia/Kolkata \
    PYTHONUTF8=1 \
    PYTHONUNBUFFERED=1 \
    DEAL_HUNTER_DATA_DIR=/var/lib/deal-hunter \
    DEAL_HUNTER_ENV_FILE=/run/secrets/deal_hunter_env \
    DASHBOARD_HOST=0.0.0.0 \
    DASHBOARD_PORT=8000

# Private dashboard port
EXPOSE 8000

# Health check probes liveness endpoint
HEALTHCHECK --interval=30s --timeout=10s --start-period=45s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health/live')" || exit 1

CMD ["python", "main.py"]
