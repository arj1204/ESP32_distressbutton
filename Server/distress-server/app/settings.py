"""Settings that the dashboard can change, saved to data/settings.json.

On first run, values are imported from the old .env file so nothing has to be retyped.
Secrets (bot token, device key) are stored here in plain text on this PC only;
the dashboard only ever receives masked versions.
"""
import copy
import json
import os
import re
import secrets
import threading
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = BASE_DIR / "data"
SETTINGS_FILE = DATA_DIR / "settings.json"

DEFAULTS = {
    "device_api_key": "",
    # One shared bot for every user. Alerts go only to the caregiver chats of the user (see below).
    "telegram": {"bot_token": "", "enabled": True},
    # user_id (sent by the ESP32) -> {"chat_ids": [caregiver chats], "code": pairing code}
    "caregivers": {},
    "server": {"port": 8000, "bind": "0.0.0.0", "mdns": True, "announce_ip": ""},
    # type number (as text) -> how that button is shown and alerted.
    # Must match the type numbers in the firmware's config.h.
    "buttons": {
        "1": {"label": "I need help",     "icon": "✋",       "alert": True, "silent": False},
        "2": {"label": "I need a break",  "icon": "⏸️", "alert": True, "silent": False},
        "3": {"label": "I'm overwhelmed", "icon": "\U0001F635",   "alert": True, "silent": False},
        "4": {"label": "I'm hungry",      "icon": "\U0001F34E",   "alert": True, "silent": True},
        "5": {"label": "I'm okay",        "icon": "\U0001F44D",   "alert": True, "silent": True},
        "6": {"label": "I want to leave", "icon": "\U0001F6AA",   "alert": True, "silent": False},
        "7": {"label": "Test button",     "icon": "\U0001F9EA",   "alert": True, "silent": True},
    },
    # Off by default: the current firmware only talks to the server when a button is pressed,
    # so "no message for a while" does not mean the device is broken.
    "monitoring": {"offline_alerts": False, "offline_after_min": 60},
    "battery": {"empty_mv": 3300, "full_mv": 4200},
    "retention_days": 30,
    "startup": {"open_browser": True, "autostart": False},
}

_lock = threading.Lock()
_settings = None


def _merge(defaults, saved):
    """Defaults, overwritten by whatever is saved (so new settings get default values)."""
    out = copy.deepcopy(defaults)
    for k, v in (saved or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict) and k not in ("buttons", "caregivers"):
            out[k] = _merge(out[k], v)
        else:
            out[k] = v
    return out


def _import_env():
    """Read the old .env once, so existing values carry over."""
    s = copy.deepcopy(DEFAULTS)
    env_file = BASE_DIR / ".env"
    if not env_file.exists():
        return s
    try:
        from dotenv import dotenv_values
        env = dotenv_values(env_file)
    except ImportError:
        env = {}
        for line in env_file.read_text(encoding="utf-8").splitlines():
            if "=" in line and not line.lstrip().startswith("#"):
                k, v = line.split("=", 1)
                env[k.strip()] = v.strip().strip('"').strip("'")
    s["device_api_key"] = env.get("DEVICE_API_KEY") or ""
    s["telegram"]["bot_token"] = env.get("TELEGRAM_BOT_TOKEN") or ""
    if (env.get("SERVER_PORT") or "").isdigit():
        s["server"]["port"] = int(env["SERVER_PORT"])
    s["server"]["announce_ip"] = env.get("ANNOUNCE_IP") or ""
    return s


def load():
    global _settings
    with _lock:
        DATA_DIR.mkdir(exist_ok=True)
        if SETTINGS_FILE.exists():
            _settings = _merge(DEFAULTS, json.loads(SETTINGS_FILE.read_text(encoding="utf-8")))
        else:
            _settings = _import_env()
            _save_locked()
        return copy.deepcopy(_settings)


def get():
    with _lock:
        return copy.deepcopy(_settings)


def _save_locked():
    tmp = SETTINGS_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(_settings, indent=2, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, SETTINGS_FILE)          # atomic: never leaves a half-written file


def update(changes):
    """Apply a partial update (already validated) and save. Returns the new settings."""
    global _settings
    with _lock:
        _settings = _merge(_settings, changes)
        _save_locked()
        return copy.deepcopy(_settings)


def new_device_key():
    return secrets.token_urlsafe(24)


# ---------- Users and their caregivers ----------
USER_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")


def clean_user_id(value):
    """Make whatever the device sent safe to use as an ID (letters, digits, - and _).
    Never rejects: a distress alert must not be lost because of an odd character."""
    return re.sub(r"[^A-Za-z0-9_-]", "_", str(value or "").strip())[:64]


def new_code():
    """Pairing code a caregiver types in Telegram to link their chat to a user."""
    return secrets.token_hex(4)


def ensure_user(user_id):
    """Create the caregiver entry (with a pairing code) the first time a user is seen.
    Returns True if it was created."""
    with _lock:
        if user_id in _settings["caregivers"]:
            return False
        _settings["caregivers"][user_id] = {"chat_ids": [], "code": new_code()}
        _save_locked()
        return True


def add_caregiver(user_id, chat_id):
    """Link a chat to a user. Returns True if it was not linked before."""
    with _lock:
        entry = _settings["caregivers"].get(user_id)
        if entry is None or chat_id in entry["chat_ids"]:
            return False
        entry["chat_ids"].append(chat_id)
        _save_locked()
        return True


def remove_chat(chat_id):
    """Unlink a chat from every user. Returns the user IDs it was removed from."""
    with _lock:
        gone = []
        for uid, entry in _settings["caregivers"].items():
            if chat_id in entry["chat_ids"]:
                entry["chat_ids"].remove(chat_id)
                gone.append(uid)
        if gone:
            _save_locked()
        return gone


# ---------- What the dashboard is allowed to see ----------
def mask(secret):
    """Only the last 4 characters (enough to tell keys apart). For a bot token the
    bot's number before the colon is public anyway, so it is kept."""
    if not secret:
        return ""
    prefix = secret.split(":", 1)[0] + ":" if ":" in secret else ""
    tail = secret[-4:] if len(secret) >= 16 else ""
    return prefix + "•" * 8 + tail


def public(s):
    """Settings with secrets masked, safe to send to the browser."""
    p = copy.deepcopy(s)
    p["device_api_key"] = mask(s["device_api_key"])
    p["device_api_key_set"] = bool(s["device_api_key"])
    p["telegram"]["bot_token"] = mask(s["telegram"]["bot_token"])
    p["telegram"]["bot_token_set"] = bool(s["telegram"]["bot_token"])
    return p


# ---------- Validation of what the dashboard sends ----------
class Invalid(ValueError):
    pass


def _chat_ids(raw):
    ids = []
    for c in raw:
        c = str(c).strip()
        if not c:
            continue
        if not (c.lstrip("-").isdigit() or c.startswith("@")):
            raise Invalid(f"chat ID '{c}' should be a number (or @channelname)")
        if c not in ids:
            ids.append(c)
    return ids


def validate(changes, current):
    """Check a partial update from the dashboard. Returns (clean_changes, needs_restart)."""
    clean, restart = {}, False
    allowed = {"telegram", "caregivers", "server", "buttons", "monitoring", "battery",
               "retention_days", "startup", "device_api_key"}
    for k in changes:
        if k not in allowed:
            raise Invalid(f"unknown setting '{k}'")

    if "telegram" in changes:
        t = changes["telegram"]
        out = {}
        if "bot_token" in t:
            tok = str(t["bot_token"]).strip()
            if tok and (":" not in tok or len(tok) < 20 or " " in tok):
                raise Invalid("bot token should look like 123456789:ABC... (from @BotFather)")
            out["bot_token"] = tok
        if "enabled" in t:
            out["enabled"] = bool(t["enabled"])
        clean["telegram"] = out

    if "caregivers" in changes:
        users = {}
        for uid, c in changes["caregivers"].items():
            uid = str(uid).strip()
            if not USER_ID_RE.match(uid):
                raise Invalid(f"user ID '{uid}': use 1-64 letters, numbers, - or _ (no spaces)")
            old = current["caregivers"].get(uid, {})
            code = new_code() if c.get("regenerate") else (old.get("code") or new_code())
            users[uid] = {"chat_ids": _chat_ids(c.get("chat_ids", [])), "code": code}
        clean["caregivers"] = users

    if "device_api_key" in changes:
        key = str(changes["device_api_key"]).strip()
        if len(key) < 8:
            raise Invalid("device key must be at least 8 characters")
        clean["device_api_key"] = key

    if "server" in changes:
        sv = changes["server"]
        out = {}
        if "port" in sv:
            port = int(sv["port"])
            if not 1024 <= port <= 65535:
                raise Invalid("port must be between 1024 and 65535")
            out["port"] = port
        if "bind" in sv:
            if sv["bind"] not in ("0.0.0.0", "127.0.0.1"):
                raise Invalid("bind must be 0.0.0.0 (devices can reach it) or 127.0.0.1 (this PC only)")
            out["bind"] = sv["bind"]
        if "mdns" in sv:
            out["mdns"] = bool(sv["mdns"])
        if "announce_ip" in sv:
            ip = str(sv["announce_ip"]).strip()
            if ip:
                parts = ip.split(".")
                if len(parts) != 4 or not all(p.isdigit() and 0 <= int(p) <= 255 for p in parts):
                    raise Invalid("announce IP must look like 192.168.1.20 (or be empty for automatic)")
            out["announce_ip"] = ip
        restart = any(out.get(k) != current["server"].get(k) for k in out)
        clean["server"] = out

    if "buttons" in changes:
        btns = {}
        for num, b in changes["buttons"].items():
            if not str(num).isdigit():
                raise Invalid("button numbers must be whole numbers")
            label = str(b.get("label", "")).strip()
            if not label or len(label) > 60:
                raise Invalid(f"button {num}: label must be 1-60 characters")
            btns[str(num)] = {"label": label, "icon": str(b.get("icon", ""))[:8],
                              "alert": bool(b.get("alert", True)), "silent": bool(b.get("silent", False))}
        clean["buttons"] = btns

    if "monitoring" in changes:
        m = changes["monitoring"]
        out = {}
        if "offline_alerts" in m:
            out["offline_alerts"] = bool(m["offline_alerts"])
        if "offline_after_min" in m:
            v = int(m["offline_after_min"])
            if not 1 <= v <= 10080:
                raise Invalid("offline threshold must be 1-10080 minutes")
            out["offline_after_min"] = v
        clean["monitoring"] = out

    if "battery" in changes:
        e, f = int(changes["battery"].get("empty_mv", 3300)), int(changes["battery"].get("full_mv", 4200))
        if not 2500 <= e < f <= 5000:
            raise Invalid("battery: empty must be below full, both between 2500 and 5000 mV")
        clean["battery"] = {"empty_mv": e, "full_mv": f}

    if "retention_days" in changes:
        d = int(changes["retention_days"])
        if not 1 <= d <= 3650:
            raise Invalid("keep history for 1-3650 days")
        clean["retention_days"] = d

    if "startup" in changes:
        clean["startup"] = {k: bool(v) for k, v in changes["startup"].items()
                            if k in ("open_browser", "autostart")}

    return clean, restart
