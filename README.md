# OWL BOT

OWL BOT is a Telegram bot with an internal FastAPI backend. User and administrator features are delivered in Telegram; the API is a private service used by the bot, not a website or web administrator dashboard.

The current implementation supports Telegram numeric-ID owner/admin authorization, a Telegram administrator panel, SQLite persistence and migrations, optional force-join membership checks, manual payment-reference submissions and decisions, and read-only Telegram target checks. It does not submit external complaints, run personal Telegram sessions, or claim enforcement.

## Configuration and startup

1. Copy `.env.example` to `.env`.
2. Set:
   - `BOT_TOKEN` from [@BotFather](https://t.me/BotFather).
   - `OWNER_ID` to your personal Telegram numeric ID.
   - `BOT_API_KEY` to a unique random value of at least 32 characters. Generate one with `python -c "import secrets; print(secrets.token_urlsafe(32))"`.
   - `ADMIN_IDS` optionally to comma-separated numeric IDs.
3. Optionally configure force-join, manual payment instructions, support contact, and database path. Configure both force-join values together; public channel usernames must match the configured public `t.me` link.
4. Install and start (the main menu has the four requested actions; payment submissions are available under My Account):

   ```sh
   python -m venv .venv
   . .venv/bin/activate
   pip install -r requirements.txt
   pip install -e '.[dev]'
   python main.py
   ```

`python main.py` validates configuration, creates the SQLite parent directory, applies Alembic migrations, starts the private API on `127.0.0.1:8000`, and starts the Telegram bot. Missing or invalid settings cause a sanitized configuration error; secret values are not printed.

To run the bot and private backend in containers, set `.env` and run `docker compose up --build`. The migrator runs first. The SQLite database is persisted in the `owl_data` volume; the API is not published to the host.

## Environment settings

See [.env.example](./.env.example). `BOT_TOKEN`, `OWNER_ID`, and `BOT_API_KEY` are required. `ADMIN_IDS` supports multiple positive numeric Telegram IDs. MTProto `TELEGRAM_API_ID` and `TELEGRAM_API_HASH` must be supplied together when present; personal-account authorization/session use is not implemented. `SESSION_ENCRYPTION_KEY` is validated if supplied but is not used to store Telegram sessions.

`DATABASE_PATH` defaults to `data/owl.sqlite3`. SQLite foreign keys are enabled. Keep `.env` and database/backup files private and out of version control.

## Telegram administrator panel

The owner starts the panel with `/admin`. The owner ID from `OWNER_ID` always has Super Admin permissions and cannot be removed or restricted through the panel. `ADMIN_IDS` entries receive Admin permissions; additional administrators and Analyst/Moderator roles can be assigned by the owner from Telegram. Each command and callback is authorized again by the backend using the sender's numeric ID.

Implemented panel actions include dashboard and statistics, user listing/restrict/restore, case listing, manual payment review with confirmation, database-backed administrator role management, force-join/payment-instruction settings, audit logs, system health, and logout. Configuration changes, user restriction, administrator changes, and payment decisions require an explicit confirmation where applicable. Static IDs in `ADMIN_IDS` must be removed from `.env` to revoke.

## Force join and payments

For force join, configure a channel and matching public link, add the bot to the channel with sufficient permissions, and verify that Telegram allows the bot to check membership. Verification fails closed if Telegram cannot confirm membership. The backend checks membership itself before protected target checks.

Only manual payment references are supported. Users see only owner-configured instructions, and references are stored as pending. The bot does not verify blockchain/bank transactions or auto-approve payments; an authorized administrator makes the recorded decision. Payment proof upload is not implemented.

## Database, migrations, backup and restore

Alembic migrations create the persistent SQLite schema. To apply migrations manually:

```sh
alembic upgrade head
```

Create a consistent SQLite backup with:

```sh
python -m app.backup backup
```

Stop the bot before restoring. Restore requires the explicit `--confirm` flag and first creates a safety copy of the current database:

```sh
python -m app.backup restore path/to/owl.sqlite3.backup --confirm
```

Keep backups encrypted at rest using your deployment's secure storage and test restores periodically.

## Tests

```sh
python -m unittest discover -s tests -v
ruff check app migrations tests main.py
```

## Current limitations

Telegram Login/OIDC account linking, MTProto sessions, evidence-file/object storage, uploaded payment proof, background workers, user notification preferences, external complaint submission, and authorized moderation actions are not implemented. Target checks use only Bot API-accessible metadata and do not determine wrongdoing. No dashboard website is included.
