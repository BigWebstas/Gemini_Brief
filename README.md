# Gemini Brief

A self-hosted, Unraid-compatible Docker container with a Web UI where you define specific **places**, **topics**, **areas**, and optional instructions—then **Gemini with Google Search grounding** automatically searches the web on your schedule, compiles a clean Markdown briefing, displays it in the Web UI, and optionally emails it to you.

## Features

- **Structured Brief Configuration**: Enter multiple **Places**, **Topics**, **Areas / Categories**, and custom instructions per brief.
- **Google Search Grounding**: Uses the official `google-genai` SDK with Google Search enabled so briefings reflect current events, openings, news, and verifiable links.
- **Markdown-First Output**: View rendered or raw Markdown in the Web UI, copy with one click, download `.md` files, and inspect the search queries and grounded sources Gemini used.
- **Built-in Cron Scheduler**: Pick from schedule presets (daily, weekdays, weekly, every 6 hours, hourly) or enter any 5-field cron expression with per-brief timezone support.
- **Optional Email Delivery**: Send compiled briefings automatically on schedule (or re-send any past run on demand) via SMTP with both styled HTML and plain-text Markdown parts.
- **Automatic Backups & Markdown Inbox**: Runs scheduled online SQLite backups (`BACKUP_DIR`, default `/data/backups`, with automatic retention pruning and manual "Back Up Now" button) and copies each newly generated brief immediately as a `.md` file with YAML frontmatter into `/inbox` (or any custom `INBOX_DIR`).
- **Built-in Login Protection**: Optional hard-set single-user login via `AUTH_USERNAME` and `AUTH_PASSWORD` environment variables with HMAC-signed `HttpOnly` session cookies.
- **Unraid Ready**: Supports `PUID`/`PGID` (defaults `99:100`, Unraid's `nobody:users`), `UMASK`, `/data` persistent SQLite storage, OCI/Unraid labels, healthcheck, and a Community Applications XML template (`unraid/gemini-brief.xml`).

## Quick Start (Unraid)

1. Use the included template [`unraid/gemini-brief.xml`](unraid/gemini-brief.xml) (or pull `ghcr.io/bigwebstas/gemini-brief:latest` directly).
2. Map `/data` to `/mnt/user/appdata/gemini-brief` and map container port `8000` to an available host port (template default: `8765`).
3. Optionally set `GEMINI_API_KEY` and `SMTP_*` variables in the template, or leave them blank and configure them inside the Web UI **Settings** modal.
4. Open the Web UI from the Unraid Docker tab (`http://<unraid-ip>:8765/`).

## Quick Start (Docker Compose)

1. Copy the example environment file and add your Gemini API key (or configure it later in the Web UI under **Settings**):

   ```bash
   cp .env.example .env
   ```

2. Pull and start the container:

   ```bash
   docker compose up -d
   ```

3. Open the Web UI at [http://localhost:8765](http://localhost:8765).

## Configuration

All settings can be provided via environment variables **or** updated directly in the Web UI's **Settings** modal (saved in SQLite; UI values override environment defaults).

| Variable | Default | Description |
| --- | --- | --- |
| `AUTH_USERNAME` | `admin` | Hard-set login username (used when `AUTH_PASSWORD` is set) |
| `AUTH_PASSWORD` | *(empty)* | Set to enable the Web UI login page and protect all API endpoints; leave empty to disable auth |
| `AUTH_SECRET` | *(auto)* | Optional session cookie signing secret (auto-generated and persisted in `/data/gemini_brief.db` if empty) |
| `GEMINI_API_KEY` | *(empty)* | Google AI Studio / Gemini API key |
| `GEMINI_MODEL` | `gemini-2.5-flash` | Gemini model supporting Google Search grounding |
| `TZ` | `UTC` | Default container & scheduler timezone |
| `PORT` | `8000` | Internal HTTP port (`8765` host default in compose/Unraid template) |
| `PUID` / `PGID` | `99` / `100` | User/group ID for container process and `/data` ownership (Unraid `nobody:users`) |
| `UMASK` | `022` | File creation mask for `/data` |
| `DATA_DIR` | `/data` | Directory where `gemini_brief.db` is stored |
| `BACKUP_ENABLED` | `true` | Enable scheduled automatic SQLite backups |
| `BACKUP_DIR` | `/data/backups` | Destination directory for SQLite backup snapshots |
| `BACKUP_CRON` | `0 3 * * *` | 5-field cron schedule for automatic backups (uses `TZ`) |
| `BACKUP_RETENTION_COUNT` | `7` | Number of backup files to retain (`0` keeps all) |
| `INBOX_EXPORT_ENABLED` | `true` | Automatically copy each completed brief as a `.md` file to `INBOX_DIR` |
| `INBOX_DIR` | `/inbox` | Directory where Markdown copies of completed briefs are written |
| `SMTP_HOST` | *(empty)* | SMTP server hostname (e.g. `smtp.gmail.com`) |
| `SMTP_PORT` | `587` | SMTP port (`587` for STARTTLS, `465` for SSL) |
| `SMTP_USERNAME` | *(empty)* | SMTP login username |
| `SMTP_PASSWORD` | *(empty)* | SMTP password or app password |
| `SMTP_FROM` | *(empty)* | Sender address (defaults to `SMTP_USERNAME`) |
| `SMTP_TO` | *(empty)* | Default comma-separated recipient list |
| `SMTP_USE_TLS` | `true` | Use STARTTLS |
| `SMTP_USE_SSL` | `false` | Use implicit SSL/TLS |

> **Gmail tip:** Enable 2-Step Verification on your Google account, generate an App Password, and use `SMTP_HOST=smtp.gmail.com`, `SMTP_PORT=587`, `SMTP_USE_TLS=true`.

## Local Development & Tests

```bash
uv venv
source .venv/bin/activate
uv pip install -e ".[dev]"
pytest
python -m gemini_brief.main
```
