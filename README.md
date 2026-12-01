# ESP32-S3 Distress Button

A low-cost, battery-powered distress button with six labelled buttons. A press wakes the device, which sends the alert over WiFi to a local alert server. The server then posts it on Telegram to every caregiver.

**Board:** Seeed Studio XIAO ESP32-S3 · **Buzzer:** Grove Buzzer v1.2 · **Battery:** 3.7 V Li-Po, 500 mAh

```
Button press → XIAO ESP32-S3 wakes → WiFi → alert server (HTTP POST) → Telegram → caregivers' phones
```

---

## Features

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

## Buttons

| Button | XIAO pin | Type | Also used for |
|---|---|---|---|
| I need help | D0 (GPIO1) | 1 | Wake-only pair, with *I'm overwhelmed* |
| I'm overwhelmed | D1 (GPIO2) | 3 | Wake-only pair |
| I want to leave | D5 (GPIO6) | 6 | Hold while restarting to open WiFi setup |
| I need a break | D3 (GPIO4) | 2 | |
| I'm hungry | D4 (GPIO5) | 4 | WiFi reset hold, with *I'm okay* |
| I'm okay | D8 (GPIO7) | 5 | WiFi reset hold |
| Test (the board's B button) | GPIO0 | 7 | Test builds only (`ENABLE_BOOT_BUTTON_TEST`) |

When several buttons are pressed together, they're sent in the order of this table. The type numbers must match `ALERT_TYPES` on the server.

### Beeps

| You hear | Meaning |
|---|---|
| 1 short | Press received, sending |
| 1 short, then 2 short | Delivered: the server confirmed it |
| 1 short, then 1 long | Not delivered: check the WiFi, the server and `api_key` |
| 3 short | WiFi setup is opening |
| 4 short | Wake-only pair: awake, nothing sent |

### Special presses

| Action | How |
|---|---|
| Wake without sending | Hold **I need help + I'm overwhelmed** for 2 s → 4 beeps. If released sooner, both alerts are sent. |
| Add or change a WiFi network | Hold **I'm hungry + I'm okay** for 5 s → 3 beeps → let go → setup page. Or hold **I want to leave** while pressing **R** → 3 beeps. |
| Clear all saved WiFi | Keep holding **I'm hungry + I'm okay** to 10 s → 1 long beep → all networks erased → setup page opens. If released before the 3 beeps, both alerts are sent. |

---

## Hardware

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

---

## Project structure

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
```

Keep the flashing tool out of `data/`: everything in `data/` is copied onto the board.

---

## Getting started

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
api_key=paste-the-server-key-here
```

- `api_key` must be exactly the same as `DEVICE_API_KEY` on the alert server. Without it, the device sends nothing.
- To make a new key, run this on the server computer and paste the result into both places:
  ```
  python -c "import secrets; print(secrets.token_hex(16))"
  ```
- **Which server address is used**, in order: the address typed on the setup page for the current network, then `server=` in `config.txt`, then `SERVER_URL` in `config.h`.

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

Press **I'm okay**. You should hear 1 beep, then 2 beeps, and the message should appear on Telegram.

---

## Flashing without PlatformIO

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

---

## Viewing logs

Open a serial monitor at **115200 baud**: PlatformIO's **Monitor**, or the Arduino IDE's Serial Monitor with board **XIAO_ESP32S3** (esp32 by Espressif Systems, 2.0.8 or later).

Useful lines to look for:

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

---

## Feature flags (`include/config.h`)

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

## What the server receives

`POST /api/alert` with the header `X-API-Key: <api_key from config.txt>`:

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

The server replies `200` when it accepts the alert, which gives the 2 beeps. Anything else gives a long beep. The alert server itself (FastAPI + Telegram bot) is documented separately.

---

## Security

- **Never commit your secrets.** Add these to `.gitignore`:
  ```
  include/secrets.h
  data/config.txt
  .env
  ```
- **If a key or bot token ever reached git, replace it.** Removing the file doesn't remove it from the history.
- **Alerts use plain HTTP on the local network.** Use the device only on a WiFi network you trust.

## Limitations and roadmap

- **A failed alert isn't retried automatically.** After a long beep, press again.
- **Battery level isn't measured yet:** `battery_mv` is a fixed placeholder.
- **Nobody is told if the device stops working.** A daily check-in is planned.
- **Planned:** automatic retry, battery reading with a low-battery warning, faster WiFi reconnect, and showing the user and location in the Telegram message.
