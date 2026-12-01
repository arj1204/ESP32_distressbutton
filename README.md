# ESP32-S3 Distress Button

A low-cost, battery-powered distress button with six labelled buttons, and the alert server that goes with it. A press wakes the device, which sends the alert to the alert server. The server records it, shows it on a dashboard, and sends a Telegram message to **that person's caregivers**.

**Board:** Seeed Studio XIAO ESP32-S3 · **Buzzer:** Grove Buzzer v1.2 · **Battery:** 3.7 V Li-Po, 500 mAh · **Server:** Python (FastAPI) on a Windows PC · **Alerts:** Telegram bot

```mermaid
flowchart LR
    A["Button press"] --> B["XIAO ESP32-S3<br/>wakes"]
    B -->|"WiFi or internet<br/>HTTP POST + API key"| C["Alert server<br/>(PC with dashboard)"]
    C -->|"Telegram bot"| D["Caregivers of<br/>that user"]
```

The device and the server can be on the same WiFi, or the server can be at a different place: the device reaches it from any network with internet, as long as the server's address can be reached from there ([Connecting the device to the server](#part-3-connecting-the-device-to-the-server)).

---

## Contents

- [Features](#features)
- [Repository structure](#repository-structure)
- [Quick start](#quick-start)
- [Part 1: Alert server](#part-1-alert-server)
- [Part 2: Device firmware and hardware](#part-2-device-firmware-and-hardware)
- [Part 3: Connecting the device to the server](#part-3-connecting-the-device-to-the-server)
- [Alert API](#alert-api)
- [Security](#security)
- [Troubleshooting](#troubleshooting)
- [Limitations and roadmap](#limitations-and-roadmap)

---

## Features

### Device

- **Six alert buttons**, each with its own message. Pressing several at once sends them all, most urgent first.
- **Deep sleep between presses** (about 14 µA on the XIAO). Any button wakes it.
- **WiFi set up from a phone** through the device's own setup page. It saves up to 5 networks and joins one that is in range.
- **A server address per WiFi network**, so the device can move between sites that each have their own alert server.
- **Device details and API key in `config.txt`.** There are no secrets in the firmware, so `firmware.bin` can be shared.
- **Clear feedback:** 1 beep when the press is received, 2 beeps when the server confirms, a long beep when sending failed.
- **Repeat protection** (the same button within 30 s isn't re-sent) and **stuck-button handling.**
- **Wake-only button pair** and a **WiFi reset hold.**
- **No external resistors:** it uses the ESP32-S3's internal pull-downs.
- **Built-in Li-Po charging** over the XIAO's USB-C.
- **Stays awake while a computer is detected on USB,** so the serial port stays open for logs.

### Server

- **One double-click to start** (`start.bat`). It sets itself up on first run, restarts after a crash, and can start with Windows.
- **Web dashboard** to watch every alert and change every setting. Nothing needs editing in files.
- **Caregivers per user:** each alert goes only to the Telegram chats linked to that alert's `user_id`.
- **Caregivers can link themselves** by tapping a link or sending the bot `/link <user id> <code>`.
- **Detailed Telegram message:** person, button, location, time, battery, WiFi signal and event ID.
- **History that survives restarts** (SQLite), with duplicate detection and a searchable log.
- **API key check** on every alert. Wrong keys are rejected and shown in red.
- **Test press** from the dashboard and a **device simulator**, so everything can be tested without hardware.
- **Optional offline alerts** when a device goes quiet, and **mDNS** announcement on the local network.

---

## Repository structure

```
platformio.ini
include/
  config.h            pins, timings and feature flags
  secrets.h           setup-page password (private, not in git)
  device_config.h
  wifi_network.h
src/
  main.cpp            buttons, beeps, sleep and alerts
  wifi_network.cpp    WiFi, setup page, sending to the server
  device_config.cpp   reads /config.txt
data/
  config.txt          device details and API key (private, not in git)
tools/
  flash_xiao_esp32s3.py   flashes firmware.bin + config.txt without PlatformIO
server/               the alert server
  start.bat           double-click to start the server and open the dashboard
  launcher.py         starts the server, restarts it after a crash, opens the browser
  main.py             web routes: device API and dashboard API
  app/                core logic, settings, database, Telegram, mDNS, start-with-Windows
  static/index.html   the dashboard
  simulate_device.py  pretends to be an ESP32, for testing
  requirements.txt
  data/               created at run time: settings, history, logs (private, not in git)
docs/
  circuit.png, upload_mode.png, server/ (dashboard screenshots)
```

Keep the flashing tool out of `data/`: everything in the firmware's `data/` is copied onto the board.

---

## Quick start

| Step | Where | What to do |
|---|---|---|
| 1 | Server PC | Install Python 3.10+, then double-click `server/start.bat`. The dashboard opens at `http://127.0.0.1:8000/`. |
| 2 | Telegram + dashboard | Create a bot with **@BotFather**, then paste its token in **Settings › Telegram alerts** and click **Save**. |
| 3 | Dashboard | **Settings › Security › Generate a new key**, then click **Copy**. It is shown only once. |
| 4 | `data/config.txt` | Fill in `user_id`, `user_info`, `location`, `server` and `api_key` (the key from step 3). |
| 5 | PlatformIO | **Upload** the firmware, then **Upload Filesystem Image** to put `config.txt` on the board. |
| 6 | Phone | Join `Distress-Setup-<id>` and set up the WiFi. |
| 7 | Dashboard | **Settings › Users and caregivers:** link at least one caregiver to the device's `user_id`. |
| 8 | Device | Press **I'm okay**: 1 beep, then 2 beeps, and the caregiver gets a Telegram message. |

> [!IMPORTANT]
> Steps 3–4 and step 7 are the two that are most often missed. A wrong `api_key` means every alert is rejected; a `user_id` without a caregiver means alerts are recorded but **nobody is notified**.

---

## Part 1: Alert server

### Requirements

- A PC that stays on and is connected to the internet (Windows 10 or 11 for the one-click start).
- Python 3.10 or newer, from python.org. Tick **Add python.exe to PATH** when installing.
- Internet: once for the first-time setup, and all the time for Telegram.
- A Telegram bot token from **@BotFather**.

### Install and launch

1. Copy the `server/` folder to a permanent place, for example `C:\distress-server`.
2. Double-click **`start.bat`**. On the first run a window shows *First-time setup* while it creates `.venv` and installs the packages (needs internet, takes a minute or two).
3. If Windows Firewall asks about Python, click **Allow** on private networks. Without this, devices can't reach the server.
4. The dashboard opens at **`http://127.0.0.1:8000/`**.

| Task | How |
|---|---|
| Start the server | Double-click `start.bat`. If it's already running, this just opens the dashboard. |
| Close the dashboard | Close the browser tab. The server keeps running and alerts keep arriving. |
| Stop / restart | **Stop** or **Restart server** in the dashboard's top bar. |
| Start automatically | **Settings › Startup › Start the server when I log in to Windows.** |
| Run in a terminal (debugging) | `.venv\Scripts\python main.py` in the server folder, after `start.bat` has run once. |

`start.bat` runs the server in the background with no window. It restarts the server if it crashes, and after 5 crashes within 2 minutes it shows an error box with the last lines of the log. Logs are in `data\server.log` and `data\launcher.log`.

**Other systems (macOS, Linux):** create a virtual environment, run `pip install -r requirements.txt`, then `python launcher.py`. Start-with-Windows is the only Windows-only feature.

### The dashboard

The dashboard opens **only on the server PC** (`127.0.0.1`). Devices on the network can reach only the alert endpoints. Everything updates live.

![Dashboard overview](docs/server/dashboard-overview.png)

| Tab | What it shows |
|---|---|
| **Overview** | Status of the server, Telegram and the API key; each device with its user, last button, battery, signal and address; **Send a test press**. |
| **Alerts** | Every request, newest first: user, device, button, message, location, battery, signal, Telegram result. Green **OK**, grey **DUPLICATE**, red **BAD KEY**, blue **TEST**. Click a row to see its log. |
| **Server log** | One timeline of everything the server did (device, Telegram, server), with filters and search. |
| **Live view** | The same lines as a scrolling console. Click a line with an event ID to highlight every line for that event. |
| **Settings** | Every setting, below. Each card has its own **Save** button. |

The **Telegram** column in Alerts shows what happened to each alert: `sent 2/2` (delivered to every caregiver), `sent 1/2` (one chat failed), `not configured` (no bot token, or no caregiver linked to this user), `disabled`, or `off for this button`.

### Settings reference

Settings are saved in `server/data/settings.json` and take effect at once, except **Network**, which needs a restart.

| Setting | Card | Default | Allowed values |
|---|---|---|---|
| Send alerts to Telegram | Telegram alerts | On | On / off |
| Bot token | Telegram alerts | from `.env`, else empty | `123456789:ABC…` from @BotFather |
| User ID | Users and caregivers | created on first alert | 1–64 letters, digits, `-` or `_` |
| Caregiver chat IDs | Users and caregivers | none | numbers such as `512345678`, or `@channelname` |
| Pairing code | Users and caregivers | random, 8 characters | **New code** makes a new one |
| API key (device key) | Security | from `.env`, else empty | at least 8 characters |
| Open dashboard on start | Startup | On | On / off |
| Start with Windows | Startup | Off | On / off |
| Button type, icon, text, alert, silent | Buttons | types 1–7 (below) | text 1–60 characters |
| Offline alerts | Monitoring and history | Off | On / off |
| Offline after | Monitoring and history | 60 min | 1–10080 min |
| Battery empty / full | Monitoring and history | 3300 / 4200 mV | 2500–5000 mV, empty below full |
| Keep history for | Monitoring and history | 30 days | 1–3650 days |
| Port | Network (restart) | 8000 | 1024–65535 |
| Who can send alerts | Network (restart) | Devices on the WiFi | Devices on the WiFi (`0.0.0.0`, also accepts alerts from the internet) / This PC only |
| Announce on the WiFi (mDNS) | Network (restart) | On | On / off (`_distress._tcp`) |
| Announce IP | Network (restart) | empty (automatic) | an address such as `192.168.0.44` |

**Buttons on the server** must use the same type numbers as the firmware:

| Type | Text | Silent by default |
|---|---|---|
| 1 | I need help | no |
| 2 | I need a break | no |
| 3 | I'm overwhelmed | no |
| 4 | I'm hungry | yes |
| 5 | I'm okay | yes |
| 6 | I want to leave | no |
| 7 | Test button | yes |

*Silent* messages arrive in Telegram without a sound. Untick **Alert** to record a button's presses without sending Telegram.

> [!WARNING]
> Leave **Offline alerts** off with the current firmware. It only talks to the server when a button is pressed, so a device that simply wasn't pressed would look offline and caregivers would get false warnings. It becomes useful once the planned daily check-in exists.

### Telegram: one bot, caregivers per user

There is a single bot for all users. Every alert goes to the caregiver chats linked to **that alert's `user_id`**.

![Users and caregivers](docs/server/users-and-caregivers.png)

The first alert from a new `user_id` adds a row in **Settings › Users and caregivers**, with a pairing code. You can also add a user in advance with **Add user**. There are two ways to link a caregiver:

| Method | Steps |
|---|---|
| **Type the chat ID** | The caregiver opens the bot, presses **Start** and sends `/id`. The bot replies with their chat ID. Type it next to the user ID and click **Save caregivers**. |
| **Let them link themselves** | Click **Copy link** and send it to the caregiver. They tap it and press **Start**. The bot confirms, and their chat ID appears in the table by itself. They can also send `/link <user id> <code>`. |

| Bot command | What it does |
|---|---|
| `/link <user id> <code>` | Link this chat to a user (tapping the copied link does the same). |
| `/id` | Show this chat's ID. |
| `/status` | List the users this chat gets alerts for. |
| `/stop` | Stop all alerts to this chat. |

- After 5 wrong codes, a chat must wait 10 minutes. **New code** invalidates the old code; caregivers already linked stay linked.
- Self-linking uses long polling, so it works behind a home router without a webhook. If a webhook or another program reads the bot's messages, self-linking stops working (the log says so); typing chat IDs still works.
- Each caregiver must have pressed **Start** in the bot once, or Telegram refuses to deliver to them.
- **Send test message** (Settings › Telegram alerts) sends a test to every linked caregiver chat.

> [!CAUTION]
> The green **Telegram ready** label only means that at least one user has a caregiver. A user whose **Caregiver chat IDs** box is empty gets no alerts. Check the table.

What a caregiver receives, for example:

```
✋ Name, age(0001): I need help
Location: Home, ground floor
Time: 01 Dec 2026, 02:13 PM
Battery: 67% (3900 mV)
WiFi signal: -58 dBm
Event: 42
```

### The API key

Every alert carries the API key in the `X-API-Key` header. The server accepts it only if it is **exactly the same** as the key saved on the server. The key is generated on the server and given to each device through its `config.txt`.

1. Dashboard › **Settings › Security › Generate a new key**, then **OK** to confirm.
2. The key is shown **once**. Click **Copy**, and keep a copy somewhere safe.
3. Paste it into the `api_key=` line of every device's `config.txt`, then upload `config.txt` to the board.
4. Check: Settings › Security shows the key's **last 4 characters**. They must match the end of `api_key`.

![New API key window](docs/server/new-api-key.png)

- **Generate the key once and use it on every device.** Generating again replaces it, and every device is rejected until its `config.txt` has the new key.
- Already have a key (for example one made with `python -c "import secrets; print(secrets.token_hex(16))"`)? Paste it into **Use an existing key** and click **Save key** instead.
- The dashboard's text still mentions `API_KEY` in `secrets.h`. That is the old flow: with the current firmware, the key goes in `config.txt`.

### Server files and data

| Path | What it is |
|---|---|
| `data/settings.json` | Every dashboard setting, including the bot token and API key in plain text. |
| `data/distress.db` | Alert and log history (SQLite). |
| `data/server.log`, `data/launcher.log` | Logs. Read these if the server won't start. |
| `.env` | Optional. Read **only on the first start**, when `data/settings.json` doesn't exist yet. |

| `.env` line | Becomes |
|---|---|
| `DEVICE_API_KEY` | Settings › Security › API key |
| `TELEGRAM_BOT_TOKEN` | Settings › Telegram alerts › bot token |
| `SERVER_PORT` | Settings › Network › port |
| `ANNOUNCE_IP` | Settings › Network › announce IP |
| `TELEGRAM_CHAT_IDS` | **No longer used.** Link caregivers per user instead. |

### Testing without the device

- **Dashboard:** Overview › **Send a test press**. Pick a button and a user. It goes through the real path, Telegram included, and the message is marked as a test.
- **Command line**, with the server running:
  ```
  .venv\Scripts\python simulate_device.py --user-id 0001 --user-name "Name, age"
  .venv\Scripts\python simulate_device.py --all      # normal press, duplicate, wrong key, broken requests: PASS/FAIL
  ```

### Updating the server

Stop the server, copy the new files over the old ones, and keep `data/` and `.venv/`. If `requirements.txt` changed, delete `.venv\installed.ok` so `start.bat` installs the new packages.

---

## Part 2: Device firmware and hardware

### Buttons

| Button | XIAO pin | Type | Also used for |
|---|---|---|---|
| I need help | D0 (GPIO1) | 1 | Wake-only pair, with *I'm overwhelmed* |
| I'm overwhelmed | D1 (GPIO2) | 3 | Wake-only pair |
| I want to leave | D5 (GPIO6) | 6 | Hold while restarting to open WiFi setup |
| I need a break | D3 (GPIO4) | 2 | |
| I'm hungry | D4 (GPIO5) | 4 | WiFi reset hold, with *I'm okay* |
| I'm okay | D8 (GPIO7) | 5 | WiFi reset hold |
| Test (the board's B button) | GPIO0 | 7 | Test builds only (`ENABLE_BOOT_BUTTON_TEST`) |

When several buttons are pressed together, they're sent in the order of this table. The type numbers must match **Settings › Buttons** on the server.

### Beeps

| You hear | Meaning |
|---|---|
| 1 short | Press received, sending |
| 1 short, then 2 short | Delivered: the server confirmed it |
| 1 short, then 1 long | Not delivered: check the WiFi, the server and `api_key` |
| 3 short | WiFi setup is opening |
| 4 short | Wake-only pair: awake, nothing sent |

2 beeps mean the **server** accepted the alert. Whether a caregiver was notified is shown in the dashboard's Telegram column.

### Special presses

| Action | How |
|---|---|
| Wake without sending | Hold **I need help + I'm overwhelmed** for 2 s → 4 beeps. If released sooner, both alerts are sent. |
| Add or change a WiFi network | Hold **I'm hungry + I'm okay** for 5 s → 3 beeps → let go → setup page. Or hold **I want to leave** while pressing **R** → 3 beeps. |
| Clear all saved WiFi | Keep holding **I'm hungry + I'm okay** to 10 s → 1 long beep → all networks erased → setup page opens. If released before the 3 beeps, both alerts are sent. |

### Hardware

| Ref | Part | Connects to |
|---|---|---|
| U1 | Seeed XIAO ESP32-S3 (not the Sense version) | – |
| SW1–SW6 | Push buttons | 3V3 ↔ D0, D1, D3, D4, D5, D8 |
| J1 | Grove Buzzer v1.2 | SIG → D9, NC open, VCC → 3V3, GND → GND |
| J2 | Battery connector (JST-PH 2-pin) | + → BAT+, − → BAT− |
| BT1 | Li-Po 3.7 V 500 mAh, with protection board | J2 |
| SW7 | Slide switch (optional) | in the + line, J2 → BAT+ |
| J3 | 2-pin header (optional, for logs) | D6 (TX), GND |

![Complete circuit](docs/circuit.png)

**Wiring notes**
- **Buttons:** wire each one 3V3 → button → pin. No pull-down resistors are needed: the firmware uses the chip's internal pull-downs, so keep `BENCH_TEST 1`. On 4-leg buttons, use diagonally opposite legs.
- **Buzzer:** the Grove Buzzer has its own transistor. The firmware holds D9 low during sleep, so it stays silent.
- **Battery:** solder it to the **BAT+ / BAT− pads on the underside** of the XIAO. BAT− is the pad nearer the USB-C port. The XIAO charges it from USB-C (about 50 mA), so no extra charger is needed. Check the battery's polarity first: reversing it destroys the board.
- **The 5V pin has no power when running on battery.** Power everything from 3V3.
- **Fit the U.FL WiFi antenna**, or WiFi range will be poor.
- **Leave unconnected:** D2, D7, D10, 5V and the buzzer's NC pin.

### 1. Create `include/secrets.h`

```cpp
#pragma once
const char* const WIFI_SSID     = "your-wifi";              // only used when ENABLE_WIFI_SETUP = 0
const char* const WIFI_PASS     = "your-wifi-password";
const char* const SETUP_AP_PASS = "at-least-8-characters";  // password of the Distress-Setup-<id> WiFi
```

### 2. Create `data/config.txt`

```
user_id=0001
user_info=Name, age
location=Home, ground floor
server=192.168.0.44:8000
api_key=paste-the-key-generated-on-the-server
```

| Line | What it is | Rules (enforced by the server) |
|---|---|---|
| `user_id` | Who owns the button. Caregivers are linked to this ID on the server. | 1–64 letters, digits, `-` or `_`; other characters become `_`. Sent as text, so `0001` keeps its zeros. |
| `user_info` | The person's name, shown to caregivers as `Name, age(0001)`. | Up to 64 characters. |
| `location` | Where the person is. Sent in every alert. | Up to 128 characters. |
| `server` | The alert server's address. | See [Part 3](#part-3-connecting-the-device-to-the-server). |
| `api_key` | The key generated on the server ([The API key](#the-api-key)). | Exactly the same as on the server. Without it, the device sends nothing. |

Each device gets its **own** `config.txt`: its own `user_id`, `user_info` and `location`, with the same `server` and `api_key` as the other devices.

### 3. Build and upload (PlatformIO)

1. Open the folder in VS Code with the PlatformIO extension.
2. Click **Build**, then **Upload**.
3. Run **Upload Filesystem Image** to copy `data/config.txt` onto the board.

If the board is asleep, its USB port is gone and the upload can't find it. Put it into **upload mode** first: hold **B**, press and release **R**, then release **B**.

![Upload mode: B and R buttons](docs/upload_mode.png)

### 4. Set up WiFi

1. On first power-on with no network saved, the device gives **3 beeps** and opens its setup network.
2. On a phone, join **`Distress-Setup-dev1`** using `SETUP_AP_PASS` as the password.
3. Open **192.168.4.1** if the page doesn't open by itself.
4. Choose your network, type its password, and optionally type a server address. Tap **Save**.
5. **2 beeps** means the network is saved.

### 5. Test

Press **I'm okay**. You should hear 1 beep, then 2 beeps; a green **OK** row appears on the dashboard, and the caregiver gets the message on Telegram.

### Flashing without PlatformIO

`tools/flash_xiao_esp32s3.py` loads `firmware.bin` and `config.txt` using esptool. After a build, `firmware.bin` is at `.pio/build/xiao_esp32s3/firmware.bin`.

1. Put `flash_xiao_esp32s3.py`, `firmware.bin` and `config.txt` in one folder.
2. Put the device into upload mode (B, then R, then let go of B).
3. In a terminal in that folder, run:

```
python flash_xiao_esp32s3.py firmware.bin             # program + config.txt
python flash_xiao_esp32s3.py firmware.bin --app-only  # program only
python flash_xiao_esp32s3.py --fs-only                # config.txt only (e.g. a new api_key)
```

Use `python3` on a Mac. The first run offers to install `esptool`, `pyserial` and `littlefs-python`. Saved WiFi networks are kept.

### Viewing logs

Open a serial monitor at **115200 baud**: PlatformIO's **Monitor**, or the Arduino IDE's Serial Monitor with board **XIAO_ESP32S3** (esp32 by Espressif Systems, 2.0.8 or later).

| Line | Meaning |
|---|---|
| `Config: ... api_key=(set)` | `config.txt` was read. `MISSING` means there's no key line. |
| `ALERT: I need help (type 1)` | A press was received. |
| `WiFi: connected to ...` | It joined a saved WiFi network. |
| `WiFi: FAILED` | None of the saved networks is in range. |
| `Server replied: 200` | Delivered. |
| `Server replied: 401` | `api_key` doesn't match the server. |

The log stops at `Going to deep sleep...`, because sleep turns off the USB port. Press a button or **R** to wake it. To watch logs while it sleeps, connect a USB-serial adapter to **D6 (TX)** and GND. Then change `platformio.ini` so the logs go to that pin:

```ini
build_unflags = -DARDUINO_USB_CDC_ON_BOOT=1
build_flags   = -DARDUINO_USB_CDC_ON_BOOT=0
```

### Feature flags (`include/config.h`)

| Flag | Default | Meaning |
|---|---|---|
| `ENABLE_WIFI_SETUP` | 1 | WiFi from the phone setup page (0 = `WIFI_SSID`/`WIFI_PASS` from `secrets.h`) |
| `SETUP_IF_WIFI_FAILS` | 0 | 1 = open setup at power-on if no saved network can be reached |
| `USB_KEEPS_AWAKE` | 1 | Stay awake while a computer is detected on USB |
| `ENABLE_WAKE_PAIR` | 1 | I need help + I'm overwhelmed held for 2 s = wake without sending |
| `ENABLE_BOOT_BUTTON_TEST` | 1 | The B button sends a test alert. **Set 0 for the final build.** |
| `BENCH_TEST` | 1 | Use the internal pull-downs. **Must stay 1** with the resistor-free wiring. |
| `ENABLE_TIMER_WAKEUP` | 0 | Also wake on a timer |
| `LED_TIMING` | 1 | Slow blink patterns for an LED. **Set 0 for short buzzer beeps.** |
| `USE_ONBOARD_LED` | 0 | Show beeps on the XIAO's own LED instead of D9 |

---

## Part 3: Connecting the device to the server

### Which address the device uses

The device picks the server address in this order:

1. the address typed on the setup page for the current WiFi network,
2. `server=` in `config.txt`,
3. `SERVER_URL` in `config.h`.

| Where the device is | Address to use | What's needed |
|---|---|---|
| On the same WiFi as the server PC | The PC's local address, e.g. `192.168.0.44:8000` (shown as **Devices send to** on the dashboard's Overview) | Reserve that address for the PC in the router so it doesn't change. |
| On any other network | The public IP (or a dynamic DNS name) of the server's location, e.g. `203.0.113.25:8000` | Port forwarding at the server's location (below). |

The server also announces itself on its local network with mDNS (`_distress._tcp`). That only works on the same WiFi; across the internet, the configured address is what counts.

### Reaching the server from another network (port forwarding)

At the server's location:

1. In the router, reserve a fixed local address for the server PC (**DHCP reservation** or **address binding**), e.g. `192.168.0.44`.
2. Add a port-forwarding rule: external port **8000**, TCP → `192.168.0.44` port **8000** (the port in Settings › Network).
3. In the dashboard, keep **Settings › Network › Who can send alerts** on **Devices on the WiFi**. Despite the name, it also accepts alerts from the internet.
4. In Windows, set the PC's network to **Private** and allow Python through Windows Firewall on private networks.
5. Find the public IP: search "what is my IP" on the server PC and compare it with the WAN/Internet address on the router's status page. If they differ, or the router's address starts with `100.64`–`100.127` or `10.`, the provider shares one public IP between customers (CGNAT) and port forwarding can't work. Ask the provider for a public IP, or use the alternative below.
6. Most home connections get a new public IP from time to time. Use a dynamic DNS name (many routers have a DDNS setting), or ask for a static IP.
7. Put the address in each device's `config.txt`, e.g. `server=203.0.113.25:8000`.

**Test from outside:** on a phone using **mobile data** (WiFi off), open `http://203.0.113.25:8000/api/health`. It should show `{"service":"distress","ok":true}`. Then connect the device to the phone's hotspot and press a button: a green **OK** row appears, and its **From** column shows an outside address.

> [!NOTE]
> Many routers can't reach their own public address from inside. A test from the server's own WiFi can fail even when everything is set up correctly, so always test from mobile data.

**Alternative, only if port forwarding isn't possible:** a tunnel service such as Cloudflare Tunnel or ngrok runs on the server PC and gives it a public `https://` address to use instead. The firmware then needs HTTPS support. Don't enable any tunnel option that rewrites the Host header to localhost (in ngrok, `--host-header=rewrite`): it would open the whole dashboard to the internet.

---

## Alert API

The device sends each press as `POST /api/alert` with the header `X-API-Key: <api_key from config.txt>`:

```json
{
  "device_id": "dev1",
  "user_id": "0001",
  "user_info": "Name, age",
  "location": "Home, ground floor",
  "event_id": "42",
  "ts": 1234,
  "battery_mv": 3900,
  "rssi": -58,
  "type": 1
}
```

| Field | Required | Meaning |
|---|---|---|
| `device_id` | yes | The device's ID, up to 64 characters. |
| `event_id` | yes | Unique for each press, up to 64 characters (see below). |
| `ts` | yes | Time of the press (Unix seconds). If the device clock isn't set, the server uses its own time. |
| `battery_mv` | yes | Battery voltage in mV. |
| `rssi` | no | WiFi signal in dBm. |
| `type` | yes | Button type (1–7). |
| `user_id` | no | Who owns the button. Must be a JSON **string**; a number makes the server reject the alert. If missing, `device_id` is used. |
| `user_info` (or `user_name`) | no | The person's name, up to 64 characters. |
| `location` | no | Up to 128 characters. |
| `message` | no | Free text shown to caregivers, up to 500 characters (not sent by the current firmware). |

| Server reply | Meaning | Device |
|---|---|---|
| `200 {"status":"ok"}` | Accepted; Telegram is sent in the background. | 2 beeps |
| `200 {"status":"duplicate"}` | This `event_id` was already received from this device. Nothing new is sent. | 2 beeps |
| `401` | Wrong or missing API key. | long beep |
| `400` / `422` | Missing or invalid fields. | long beep |

> [!IMPORTANT]
> **`event_id` must never repeat for the same device.** The server ignores any `event_id` it has already received from that `device_id` within the history period (30 days by default), and still answers `200`, so the device gives its "delivered" beeps but **no caregiver is notified**. If the firmware's counter starts again after a power loss, battery change or reflash, make the ID unique across restarts, for example by adding a boot counter kept in flash (`<boot>-<count>`).

Other endpoints: `GET /api/health` returns `{"service":"distress","ok":true}` (useful for testing reachability), and `GET /api/hello?nonce=<8–64 chars>` returns an HMAC-SHA256 of the nonce with the API key, so a device can check it found the right server without sending the key.

---

## Security

- **Never commit your secrets.** Add these to `.gitignore`:
  ```
  include/secrets.h
  data/config.txt
  .env
  server/.env
  server/data/
  server/.venv/
  ```
- **If a key or bot token ever reached git, replace it.** Removing the file doesn't remove it from the history.
- **The dashboard opens only on the server PC.** Remote devices can reach only `/api/alert`, `/api/hello` and `/api/health`, and the dashboard checks the origin of every change.
- **Alerts use plain HTTP.** On the local network, use the device only on WiFi you trust. Over the internet (port forwarding), the API key and alert details travel unencrypted: keep the key private and don't publish the server's address.
- `server/data/settings.json` holds the bot token and API key in plain text. Don't share the `data` folder.

---

## Troubleshooting

| What you see | What to do |
|---|---|
| Long beep after a press | Check the WiFi, the server address and `api_key`. The device's log shows `Server replied: ...`. |
| Red **BAD KEY** rows on the dashboard / `Server replied: 401` | `api_key` in `config.txt` doesn't match the server. Compare the last 4 characters in Settings › Security, fix `config.txt`, and upload it again (`--fs-only`). |
| 2 beeps but no Telegram message | Check the Alerts tab: `not configured` means no caregiver is linked to that `user_id`; `DUPLICATE` means the `event_id` was reused (see [Alert API](#alert-api)). |
| Telegram: "chat not found" | Wrong chat ID, or the caregiver hasn't pressed **Start** in the bot. |
| Telegram: "Unauthorized" | Wrong or revoked bot token. Get it again from @BotFather. |
| Nothing arrives from a device on another network | Open `/api/health` from mobile data. If it doesn't load, check port forwarding, the firewall, CGNAT, and whether the public IP has changed. |
| Works from outside but not with the public address from the server's WiFi | Normal for many routers. Devices on the server's WiFi should use the local address. |
| Error box: "The server keeps crashing" | The box shows the reason; the full log is `server\data\server.log`. |
| "Port 8000 is already used" | Another program (often an older copy of the server) is using it. End `python.exe` in Task Manager, or change the port. |
| "the dashboard is only available on this PC" | Open it on the server PC, at `http://127.0.0.1:8000/`. |
| Upload can't find the board | It's asleep. Hold **B**, press **R**, release **B**, then upload. |

---

## Limitations and roadmap

- **A failed alert isn't retried automatically.** After a long beep, press again.
- **Battery level isn't measured yet:** `battery_mv` is a fixed placeholder, so the battery shown on the dashboard and in Telegram isn't real.
- **Nobody is told if the device stops working.** The server already supports offline alerts; they need the planned daily check-in from the firmware.
- **The server runs on one PC.** If that PC is off, asleep or offline, no alerts are delivered.
- **Plain HTTP** between the device and the server.
- **Planned:** automatic retry, battery reading with a low-battery warning, faster WiFi reconnect, a daily check-in, and updating the dashboard's API key text to refer to `config.txt`.
