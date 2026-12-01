# Distress Server

Receives button presses from the ESP32 over WiFi, sends Telegram alerts to caregivers,
and shows everything on a dashboard at http://127.0.0.1:8000/ (or the port you set).

## Start

1. Copy your existing `.env` into this folder (only needed once: its values are imported
   into `data/settings.json` on first start, after which everything is set from the dashboard).
2. Double-click **start.bat**. The first time it creates `.venv` and installs packages (needs internet).
3. The dashboard opens in your browser. Close the browser any time; the server keeps running.

To start it automatically when you log in: Settings > Startup > "Start the server when I log in to Windows".
To stop it: the **Stop** button on the dashboard.

## What the ESP32 sends

`POST /api/alert` (header `X-API-Key`) takes the same fields as before, plus three **optional** ones:

```json
{"device_id": "dev1", "event_id": "123", "ts": 1767000000, "battery_mv": 3900, "rssi": -58, "type": 1,
 "user_id": "u1", "user_info": "Grandma", "location": "calicut", "message": "Please come to the kitchen"}
```

- `user_id`: who owns the button. Letters, digits, `-` and `_` (anything else becomes `_`), max 64. Caregivers are linked to this ID.
- `user_info` (or `user_name`, same thing): the person's name, shown as `Grandma(u1)` in the dashboard and every Telegram message (max 64).
- `location`: shown in the dashboard and sent to caregivers (max 128).
- `message`: free text shown in the dashboard and sent to caregivers (max 500).

Firmware that does not send them keeps working: the `device_id` is then used as the user ID.
The device key in Settings > Security must equal `API_KEY` in the firmware's `secrets.h`.

## Telegram: one bot for everyone, caregivers per user

There is a single bot (one token, Settings > Telegram alerts) for all users. Every alert goes to the
caregiver chats set for **that user's ID**, with all the details: user name and ID, message, button,
time, battery, WiFi signal and event ID. If a user has no caregiver yet, nobody is notified (the log says so), so link one early.

The first alert from a new user ID creates a row in Settings > **Users and caregivers** with a pairing code.
Two ways to add a caregiver:

1. **Type the chat ID** in that row and press *Save caregivers* (the caregiver must have pressed Start in the bot once).
   The caregiver can message the bot `/id` to learn their chat ID.
2. **Let them link themselves**: press *Copy link* and send it to the caregiver (or tell them to message the bot
   `/link <user id> <code>`). The bot adds their chat ID automatically. Wrong codes are rate limited.
   *New code* invalidates the old one (already linked caregivers stay linked).

Bot commands: `/link <user id> <code>`, `/status`, `/id`, `/stop` (unlink this chat from everyone).
Self-linking uses Telegram long polling, so it works behind a home router or ngrok without a webhook.
If a webhook is set on the bot, or another program reads its messages, linking by command will not work (the log says so);
typing chat IDs still does.

## Testing without the ESP32

- Dashboard: Overview > "Send a test press" (goes through the real path, Telegram included, marked TEST).
- Command line: `.venv\Scripts\python simulate_device.py --user-id u1 --user-name Grandma --message "Hi"` sends a press with user details; `--all` tests a normal press, a duplicate,
  a wrong key and broken requests, and prints PASS/FAIL.

## Live view

The **Live view** tab shows what the server saw (device, Telegram and server lines) as it happens.
Clicking a line that has an event ID highlights every line for that event.

## Files

| File | What it does |
|---|---|
| `main.py` | Web routes: device API and dashboard API |
| `app/core.py` | What happens to an alert: key check, duplicates, recording, caregiver routing, bot commands |
| `app/settings.py` | Settings saved in `data/settings.json`, with validation |
| `app/db.py` | SQLite history in `data/distress.db` (survives restarts) |
| `app/telegram.py` | Background Telegram queue with retries; polls the bot so caregivers can link themselves |
| `app/mdns.py` | Announces `_distress._tcp` so devices find the server |
| `app/autostart.py` | Start with Windows (Startup folder) |
| `launcher.py` | Starts the server, restarts it if it crashes, opens the browser |
| `static/index.html` | The dashboard |
| `simulate_device.py` | Pretends to be the ESP32 |

`data/` holds your settings, including the bot token and device key in plain text. Don't share or commit it.
Logs from the background process are in `data/server.log` and `data/launcher.log`.

## Who can reach what

- Devices on the WiFi can only use `/api/alert`, `/api/hello` and `/api/health`.
- The dashboard and all settings work only from this PC (127.0.0.1). Changes need a token the page
  fetches, so other websites open in your browser cannot change settings.
- Windows Firewall may ask whether to allow Python on private networks the first time. Allow it,
  or devices cannot reach the server.
