FROM python:3.12-slim

LABEL org.opencontainers.image.title="Gemini Brief" \
      org.opencontainers.image.description="Scheduled Gemini Google Search briefings with Web UI, Markdown output, and email delivery." \
      org.opencontainers.image.source="https://github.com/BigWebstas/Gemini_Brief" \
      org.opencontainers.image.url="https://github.com/BigWebstas/Gemini_Brief" \
      org.opencontainers.image.licenses="MIT" \
      net.unraid.docker.managed="dockerman" \
      net.unraid.docker.webui="http://[IP]:[PORT:8000]/" \
      net.unraid.docker.icon="https://raw.githubusercontent.com/BigWebstas/Gemini_Brief/main/unraid/gemini-brief-icon.png"

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    DATA_DIR=/data \
    BACKUP_ENABLED=true \
    BACKUP_DIR=/data/backups \
    BACKUP_CRON="0 3 * * *" \
    BACKUP_RETENTION_COUNT=7 \
    INBOX_EXPORT_ENABLED=true \
    INBOX_DIR=/inbox \
    HOST=0.0.0.0 \
    PORT=8000 \
    TZ=UTC \
    PUID=99 \
    PGID=100 \
    UMASK=022

WORKDIR /app

RUN mkdir -p /data /inbox && chmod 777 /data /inbox

COPY pyproject.toml ./
COPY gemini_brief ./gemini_brief

RUN pip install --no-cache-dir .

EXPOSE 8000
VOLUME ["/data", "/inbox"]

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/api/health', timeout=3)" || exit 1

ENTRYPOINT ["python", "-m", "gemini_brief.entrypoint"]
CMD ["python", "-m", "gemini_brief.main"]
