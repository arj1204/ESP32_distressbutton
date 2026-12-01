"""The server's behaviour, independent of the web framework.

main.py only translates HTTP requests into calls on Core, so all of this can be
tested with plain Python.
"""
import hashlib
import hmac
import secrets
import threading
import time
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from . import settings
from .db import DB, DB_FILE
from .hub import Hub
from .mdns import Announcer
from .telegram import Telegram

try:
    IST = ZoneInfo("Asia/Kolkata")
except ZoneInfoNotFoundError:
    # Windows has no timezone database unless the 'tzdata' package is installed.
    # India has no daylight saving, so a fixed +05:30 is exactly right.
    IST = timezone(timedelta(hours=5, minutes=30), "IST")
VALID_TS = 1_700_000_000          # device timestamps before this mean "clock not set yet"


class Core:
    def __init__(self, db_path=DB_FILE):
        settings.load()
        self.db = DB(db_path)
        self.hub = Hub()
        self.started = time.time()
        self.restart_pending = False
        self._link_fails = {}                      # chat id -> times of wrong pairing attempts
        self.telegram = Telegram(settings.get,
                                 lambda lvl, msg, dev=None, evt=None: self.log("TELEGRAM", lvl, msg, dev, evt),
                                 on_command=self.handle_bot_command)
        self.announcer = Announcer(lambda lvl, msg: self.log("SERVER", lvl, msg))
        self._stop = threading.Event()
        threading.Thread(target=self._housekeeping, name="housekeeping", daemon=True).start()

    # ---------- logging ----------
    def log(self, source, level, message, device_id=None, event_id=None):
        row = self.db.add_log(source, level, message, device_id, event_id)
        self.hub.publish("log", row)
        try:
            print(f"[{source}] {level.upper()}: {message}", flush=True)
        except (UnicodeEncodeError, OSError):      # odd console encodings must never break an alert
            pass
        return row

    # ---------- formatting ----------
    def button(self, type_):
        b = settings.get()["buttons"].get(str(type_))
        return b or {"label": f"Button {type_}", "icon": "\U0001F514", "alert": True, "silent": False}

    def device_name(self, device_id, user_name=None, user_id=None):
        """How a person is shown everywhere: name(id), e.g. don(0001). Without a name only the ID;
        without either, the device ID."""
        if user_name and user_id and user_name != user_id:
            return f"{user_name}({user_id})"
        return user_name or user_id or device_id

    def battery_pct(self, mv):
        bat = settings.get()["battery"]
        span = bat["full_mv"] - bat["empty_mv"]
        return max(0, min(100, round((mv - bat["empty_mv"]) * 100 / span)))

    def build_message(self, a, user_id, user_name, message, when, location=""):
        """The text caregivers receive: everything the server knows about the alert, for example
        ✋ Grandma(u1): I need help
        Message: Please come to the kitchen
        Location: Calicut
        Time: 23 Nov 2026, 08:14 PM
        Battery: 67% (3900 mV)
        WiFi signal: -58 dBm
        Event: 1234
        """
        b = self.button(a["type"])
        name = self.device_name(a["device_id"], user_name, user_id)
        when_txt = datetime.fromtimestamp(when, IST).strftime("%d %b %Y, %I:%M %p")
        lines = [f"{b['icon']} {name}: {b['label']}"]
        if message:
            lines.append(f"Message: {message}")
        if location:
            lines.append(f"Location: {location}")
        lines += [f"Time: {when_txt}",
                  f"Battery: {self.battery_pct(a['battery_mv'])}% ({a['battery_mv']} mV)"]
        if a.get("rssi") is not None:
            lines.append(f"WiFi signal: {a['rssi']} dBm")
        lines.append(f"Event: {a['event_id']}")
        return "\n".join(lines)

    def recipients(self, user_id):
        """Caregiver chats linked to this user (empty if none yet)."""
        chats = settings.get()["caregivers"].get(user_id, {}).get("chat_ids", [])
        return list(chats), bool(chats)

    # ---------- device API ----------
    def key_ok(self, provided):
        key = settings.get()["device_api_key"]
        return bool(key) and secrets.compare_digest((provided or "").encode(), key.encode())

    def hello_proof(self, nonce):
        """Prove we know the shared key by returning HMAC-SHA256(key, nonce). Never sends the key."""
        key = settings.get()["device_api_key"]
        if not key or not (8 <= len(nonce) <= 64):
            return None
        return hmac.new(key.encode(), nonce.encode(), hashlib.sha256).hexdigest()

    def handle_alert(self, a, provided_key, client_ip, source="device"):
        """a: dict with device_id, event_id, ts, battery_mv, rssi, type.
        Returns (http_status, json_body). Same answers as the original main.py."""
        dev, evt, type_ = a["device_id"], a["event_id"], a["type"]
        label = self.button(type_)["label"]
        # Who is behind the button. Older firmware sends nothing: then the device ID is the user ID.
        uid = settings.clean_user_id(a.get("user_id") or dev)
        uname = str(a.get("user_name") or a.get("user_info") or "").strip()[:64]   # firmware sends user_info
        loc = str(a.get("location") or "").strip()[:128]
        msg = str(a.get("message") or "").strip()[:500]
        who = dict(user_id=uid, user_name=uname, message=msg, location=loc)

        # 1. Check the key
        if not self.key_ok(provided_key):
            row = self.db.add_event(status="BAD KEY", device_id=dev, event_id=evt, type=type_, label=label,
                                    client_ip=client_ip, **who)
            self.hub.publish("event", row)
            why = "no device key is set in Settings" if not settings.get()["device_api_key"] else "wrong API key"
            self.log("DEVICE", "warn", f"Rejected alert from {client_ip}: {why}", dev, evt)
            return 401, {"detail": "bad api key"}

        # 2. Ignore repeats, but still answer 200 so the device deletes its copy
        if not self.db.mark_seen(dev, evt):
            row = self.db.add_event(status="DUPLICATE", device_id=dev, event_id=evt, type=type_, label=label,
                                    battery_mv=a["battery_mv"], rssi=a.get("rssi"), client_ip=client_ip, **who)
            self.hub.publish("event", row)
            self.log("DEVICE", "info", f"Duplicate of event {evt} ignored (device resent it)", dev, evt)
            return 200, {"status": "duplicate"}

        # 3. Record, answer, and send Telegram in the background
        when = a["ts"] if a["ts"] > VALID_TS else int(time.time())
        was_offline = False
        if settings.ensure_user(uid):                # first time we see this user: make a pairing code
            self.log("SERVER", "info", f"New user '{uid}'. Link caregivers in Settings > Users and caregivers.", dev, evt)
            self.hub.publish("settings", settings.public(settings.get()))
        if source == "device":                       # test presses don't count as the device being alive
            was_offline = self.db.touch_device(dev, client_ip, a["battery_mv"], a.get("rssi"), type_, uid, uname)
            self.db.touch_user(uid, uname, dev, msg)
            self.hub.publish("devices", self.devices())
            self.hub.publish("users", self.users())
        b = self.button(type_)
        status = "TEST" if source == "dashboard" else "OK"
        row = self.db.add_event(status=status, device_id=dev, event_id=evt, type=type_, label=label,
                                battery_mv=a["battery_mv"], rssi=a.get("rssi"), device_ts=a["ts"],
                                client_ip=client_ip, telegram="queued" if b["alert"] else "off for this button", **who)
        self.hub.publish("event", row)
        self.log("DEVICE", "info",
                 f"{'Test press' if source == 'dashboard' else 'Alert'} '{label}' | user {uname or '-'} ({uid})"
                 f"{' | message: ' + msg if msg else ''} | battery {a['battery_mv']} mV "
                 f"({self.battery_pct(a['battery_mv'])}%) | rssi {a.get('rssi')} | from {client_ip}", dev, evt)

        if was_offline and settings.get()["monitoring"]["offline_alerts"]:
            self.telegram.enqueue(f"✅ {self.device_name(dev, uname, uid)}'s button is back online.", silent=True,
                                  device_id=dev, chat_ids=self.recipients(uid)[0])
        if b["alert"]:
            def done(summary, row_id=row["id"]):
                self.hub.publish("event", self.db.set_telegram(row_id, summary))
            text = self.build_message(a, uid, uname, msg, when, loc)
            if source == "dashboard":
                text = "[TEST from dashboard, not a real press]\n" + text
            chats, linked = self.recipients(uid)
            if not linked:
                self.log("TELEGRAM", "warn", f"No caregiver is linked to user '{uid}', so nobody was notified. "
                                             "Add a caregiver chat ID for this user in Settings.", dev, evt)
            self.telegram.enqueue(text, silent=b["silent"], done=done, device_id=dev, event_id=evt, chat_ids=chats)
        return 200, {"status": "ok"}

    def simulate(self, type_, device_id, user_id=None, user_name=None, message=None):
        """A pretend button press from the dashboard, through exactly the same path as a real one."""
        a = {"device_id": device_id, "event_id": f"dash-{int(time.time() * 1000)}", "ts": int(time.time()),
             "battery_mv": 3900, "rssi": None, "type": int(type_),
             "user_id": user_id, "user_name": user_name, "message": message}
        return self.handle_alert(a, settings.get()["device_api_key"], "dashboard", source="dashboard")

    # ---------- Telegram bot: caregivers link themselves ----------
    BOT_HELP = ("This bot sends distress alerts to caregivers.\n"
                "To receive alerts for someone, send:\n/link <user id> <code>\n"
                "(or tap the link you were given). Ask the person who set up the button for the user ID and code.\n"
                "/status shows who you get alerts for. /id shows this chat's ID. /stop stops all alerts to this chat.")

    def handle_bot_command(self, chat, text, sender):
        """Called for every message sent to the bot. Returns the reply (or None to stay silent)."""
        parts = text.strip().split()
        if not parts or not parts[0].startswith("/"):
            return self.BOT_HELP
        cmd, args = parts[0].split("@")[0].lower(), parts[1:]
        if cmd in ("/start", "/link"):
            if len(args) == 1 and "_" in args[0]:        # tapped link: /start <userid>_<code>
                uid, code = args[0].rsplit("_", 1)
            elif len(args) >= 2:
                uid, code = args[0], args[1]
            else:
                return self.BOT_HELP
            return self._link(chat, sender, uid, code)
        if cmd == "/id":
            return f"This chat's ID is {chat}. A caregiver chat ID in the dashboard must be this number."
        if cmd == "/stop":
            gone = settings.remove_chat(chat)
            if gone:
                self.log("TELEGRAM", "info", f"Chat {chat} unlinked itself from: {', '.join(gone)}")
                self.hub.publish("settings", settings.public(settings.get()))
                self.hub.publish("status", self.status())
            return "You will no longer get alerts here." if gone else "This chat is not linked to anyone."
        if cmd == "/status":
            mine = [u for u, c in settings.get()["caregivers"].items() if chat in c["chat_ids"]]
            if not mine:
                return "This chat is not linked to anyone yet.\n\n" + self.BOT_HELP
            names = []
            for u in mine:
                row = self.db.user(u)
                names.append(f"{self.device_name(u, (row or {}).get('user_name'), u)}")
            return "You get alerts for:\n" + "\n".join(names)
        return self.BOT_HELP

    def _link(self, chat, sender, uid, code):
        now = time.time()
        fails = [t for t in self._link_fails.get(chat, []) if now - t < 600]
        if len(fails) >= 5:
            return "Too many wrong attempts. Please wait 10 minutes and try again."
        entry = settings.get()["caregivers"].get(settings.clean_user_id(uid))
        if not entry or not secrets.compare_digest(code.encode(), entry["code"].encode()):
            self._link_fails[chat] = fails + [now]
            self.log("TELEGRAM", "warn", f"Chat {chat} ({sender}) gave a wrong user ID or code")
            return "That user ID or code is not right. Please check it with the person who set up the button."
        uid = settings.clean_user_id(uid)
        row = self.db.user(uid)
        name = self.device_name(uid, (row or {}).get("user_name"), uid)
        added = settings.add_caregiver(uid, chat)
        if added:
            self.log("TELEGRAM", "info", f"Chat {chat} ({sender}) is now a caregiver of '{uid}'")
            self.hub.publish("settings", settings.public(settings.get()))
            self.hub.publish("status", self.status())
        return f"✅ You will now get alerts for {name}. Send /stop to stop them." if added \
            else f"You already get alerts for {name}."

    # ---------- status for the dashboard ----------
    def users(self):
        out = []
        for u in self.db.users():
            u["caregivers"] = len(settings.get()["caregivers"].get(u["user_id"], {}).get("chat_ids", []))
            out.append(u)
        return out

    def devices(self):
        out = []
        for d in self.db.devices():
            d["name"] = self.device_name(d["device_id"], d.get("user_name"), d.get("user_id"))
            d["battery_pct"] = self.battery_pct(d["battery_mv"]) if d["battery_mv"] else None
            d["last_label"] = self.button(d["last_type"])["label"] if d["last_type"] is not None else None
            out.append(d)
        return out

    def status(self):
        s = settings.get()
        t = self.telegram
        return {
            "started": self.started,
            "now": time.time(),
            "port": s["server"]["port"],
            "bind": s["server"]["bind"],
            "lan_url": f"http://{self.announcer.address}" if self.announcer.address else None,
            "mdns": self.announcer.state,
            "device_key_set": bool(s["device_api_key"]),
            "telegram": {"configured": t.configured(), "enabled": s["telegram"]["enabled"],
                         "caregiver_chats": len({c for u in s["caregivers"].values() for c in u["chat_ids"]}),
                         "bot": t.bot_username,
                         "last_error": t.last_error, "last_ok_at": t.last_ok_at},
            "restart_pending": self.restart_pending,
        }

    # ---------- background ----------
    def _housekeeping(self):
        last_purge = 0
        while not self._stop.wait(30):
            s = settings.get()
            try:
                if s["monitoring"]["offline_alerts"]:
                    cutoff = time.time() - s["monitoring"]["offline_after_min"] * 60
                    for d in self.db.mark_offline_older_than(cutoff):
                        name = self.device_name(d["device_id"], d.get("user_name"), d.get("user_id"))
                        mins = s["monitoring"]["offline_after_min"]
                        self.log("SERVER", "warn", f"{name} has not been heard from for {mins} min", d["device_id"])
                        self.telegram.enqueue(f"⚠️ No signal from {name}'s button for {mins} minutes. "
                                              "It may be off, out of WiFi range, or out of battery.",
                                              device_id=d["device_id"],
                                              chat_ids=self.recipients(d.get("user_id") or d["device_id"])[0])
                        self.hub.publish("devices", self.devices())
                if time.time() - last_purge > 6 * 3600:
                    self.db.purge(s["retention_days"])
                    last_purge = time.time()
            except Exception as e:
                self.log("SERVER", "error", f"Housekeeping error: {type(e).__name__}: {e}")

    def shutdown(self):
        self._stop.set()
