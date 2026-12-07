# Bot Hosting Platform — merged build

## What is kept from the original Bot_Hosting_Bot
- Original `hosted_bots`, `pending_bots`, and `bot_logs` directory layout
- Original entrypoint discovery priority (`main.py`, `bot.py`, `app.py`, etc.)
- Original ZIP extraction approach
- Original system-Python + pip dependency installation approach
- Original `subprocess.Popen` process launching, PID tracking, stop and log files
- Original Railway `Procfile` and `railway.toml`
- Existing `hosting_bot.db` users, bots and logs are upgraded in place when SQLite fallback is used

## Added platform features
- Firebase Realtime Database with SQLite fallback
- Plans, user plans, balance, deposits and payment methods
- Multi-admin with granular permissions
- User management and support tickets
- Broadcast, statistics and Firebase management
- Auto-host and auto-start after upload when the user has an active plan (no bot approval step)

## Configuration
All settings are in `config.py`; there is no `.env` file.
The existing bot token, admin ID and Firebase settings from the supplied project are retained in `config.py`.

## Run
```bash
pip install -r requirements.txt
python bot_hosting_bot.py
```

Railway uses the supplied `Procfile` / `railway.toml`.

**Security note:** credentials are embedded in `config.py` as requested. Anyone who receives this ZIP can read them. If the ZIP is shared outside your private use, rotate the Telegram token and Firebase credentials first.
