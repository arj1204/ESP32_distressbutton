"""SQLite storage: events from devices, one unified log, and device status.

Everything survives a restart, including the duplicate check.
"""
import sqlite3
import threading
import time

from .settings import DATA_DIR

DB_FILE = DATA_DIR / "distress.db"

SCHEMA = """
CREATE TABLE IF NOT EXISTS events (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    at         REAL NOT NULL,          -- server time (unix seconds) when received
    status     TEXT NOT NULL,          -- OK, DUPLICATE, BAD KEY, TEST
    device_id  TEXT, event_id TEXT, type INTEGER, label TEXT,
    battery_mv INTEGER, rssi INTEGER, device_ts INTEGER,
    client_ip  TEXT,
    telegram   TEXT DEFAULT '-'
);
CREATE INDEX IF NOT EXISTS events_at ON events(at);

CREATE TABLE IF NOT EXISTS seen (       -- the duplicate check
    device_id TEXT NOT NULL, event_id TEXT NOT NULL, at REAL NOT NULL,
    PRIMARY KEY (device_id, event_id)
);

CREATE TABLE IF NOT EXISTS logs (
    id        INTEGER PRIMARY KEY AUTOINCREMENT,
    at        REAL NOT NULL,
    source    TEXT NOT NULL,           -- SERVER, DEVICE, TELEGRAM
    level     TEXT NOT NULL,           -- info, warn, error
    device_id TEXT, event_id TEXT,
    message   TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS logs_at ON logs(at);

CREATE TABLE IF NOT EXISTS devices (
    device_id  TEXT PRIMARY KEY,
    last_seen  REAL, last_ip TEXT,
    battery_mv INTEGER, rssi INTEGER,
    last_type  INTEGER,
    online     INTEGER DEFAULT 1,
    events     INTEGER DEFAULT 0,
    user_id    TEXT, user_name TEXT
);

CREATE TABLE IF NOT EXISTS users (      -- people who own a button (user_id comes from the ESP32)
    user_id      TEXT PRIMARY KEY,
    user_name    TEXT,
    last_seen    REAL,
    last_device  TEXT,
    last_message TEXT,
    alerts       INTEGER DEFAULT 0
);

-- Columns added after the first release; added to older databases by DB._migrate().
"""

MIGRATIONS = {
    "events": [("user_id", "TEXT"), ("user_name", "TEXT"), ("message", "TEXT"), ("location", "TEXT")],
    "devices": [("user_id", "TEXT"), ("user_name", "TEXT")],
}


class DB:
    def __init__(self, path=DB_FILE):
        DATA_DIR.mkdir(exist_ok=True)
        self.lock = threading.Lock()
        self.conn = sqlite3.connect(str(path), check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA journal_mode=WAL")
        self.conn.executescript(SCHEMA)
        self._migrate()
        self.conn.commit()

    def _migrate(self):
        for table, cols in MIGRATIONS.items():
            have = {r["name"] for r in self.conn.execute(f"PRAGMA table_info({table})")}
            for name, typ in cols:
                if name not in have:
                    self.conn.execute(f"ALTER TABLE {table} ADD COLUMN {name} {typ}")

    def _exec(self, sql, args=()):
        with self.lock:
            cur = self.conn.execute(sql, args)
            self.conn.commit()
            return cur

    def _query(self, sql, args=()):
        with self.lock:
            return [dict(r) for r in self.conn.execute(sql, args).fetchall()]

    # ---- duplicate check ----
    def mark_seen(self, device_id, event_id):
        """True if this (device, event) is new; False if it was already received."""
        with self.lock:
            try:
                self.conn.execute("INSERT INTO seen VALUES (?,?,?)", (device_id, event_id, time.time()))
                self.conn.commit()
                return True
            except sqlite3.IntegrityError:
                return False

    # ---- events ----
    def add_event(self, **e):
        e.setdefault("at", time.time())
        cols = ",".join(e)
        cur = self._exec(f"INSERT INTO events ({cols}) VALUES ({','.join('?' * len(e))})", tuple(e.values()))
        return self.get_event(cur.lastrowid)

    def get_event(self, row_id):
        rows = self._query("SELECT * FROM events WHERE id=?", (row_id,))
        return rows[0] if rows else None

    def set_telegram(self, row_id, text):
        self._exec("UPDATE events SET telegram=? WHERE id=?", (text, row_id))
        return self.get_event(row_id)

    def events(self, limit=200):
        return self._query("SELECT * FROM events ORDER BY id DESC LIMIT ?", (limit,))

    # ---- log ----
    def add_log(self, source, level, message, device_id=None, event_id=None):
        row = {"at": time.time(), "source": source, "level": level,
               "device_id": device_id, "event_id": event_id, "message": message[:2000]}
        cur = self._exec("INSERT INTO logs (at,source,level,device_id,event_id,message) VALUES (?,?,?,?,?,?)",
                         tuple(row.values()))
        row["id"] = cur.lastrowid
        return row

    def logs(self, limit=500):
        return self._query("SELECT * FROM logs ORDER BY id DESC LIMIT ?", (limit,))

    # ---- devices ----
    def touch_device(self, device_id, ip, battery_mv, rssi, type_, user_id=None, user_name=None):
        """Record that a device was heard from. Returns True if it was marked offline before."""
        with self.lock:
            row = self.conn.execute("SELECT online FROM devices WHERE device_id=?", (device_id,)).fetchone()
            was_offline = row is not None and row["online"] == 0
            self.conn.execute(
                """INSERT INTO devices (device_id,last_seen,last_ip,battery_mv,rssi,last_type,online,events,
                                       user_id,user_name)
                   VALUES (?,?,?,?,?,?,1,1,?,?)
                   ON CONFLICT(device_id) DO UPDATE SET last_seen=excluded.last_seen,
                   last_ip=excluded.last_ip, battery_mv=excluded.battery_mv, rssi=excluded.rssi,
                   last_type=excluded.last_type, online=1, events=events+1,
                   user_id=COALESCE(excluded.user_id, user_id),
                   user_name=COALESCE(NULLIF(excluded.user_name, ''), user_name)""",
                (device_id, time.time(), ip, battery_mv, rssi, type_, user_id, user_name))
            self.conn.commit()
            return was_offline

    def devices(self):
        return self._query("SELECT * FROM devices ORDER BY last_seen DESC")

    def mark_offline_older_than(self, cutoff):
        """Mark devices silent since `cutoff` offline. Returns those that just went offline."""
        with self.lock:
            rows = [dict(r) for r in self.conn.execute(
                "SELECT * FROM devices WHERE online=1 AND last_seen < ?", (cutoff,))]
            self.conn.execute("UPDATE devices SET online=0 WHERE online=1 AND last_seen < ?", (cutoff,))
            self.conn.commit()
            return rows

    # ---- users ----
    def touch_user(self, user_id, user_name, device_id, message):
        """Remember who is behind a button and what they last said."""
        self._exec(
            """INSERT INTO users (user_id,user_name,last_seen,last_device,last_message,alerts)
               VALUES (?,?,?,?,?,1)
               ON CONFLICT(user_id) DO UPDATE SET
               user_name=COALESCE(NULLIF(excluded.user_name, ''), user_name),
               last_seen=excluded.last_seen, last_device=excluded.last_device,
               last_message=excluded.last_message, alerts=alerts+1""",
            (user_id, user_name or "", time.time(), device_id, message or ""))

    def users(self):
        return self._query("SELECT * FROM users ORDER BY last_seen DESC")

    def user(self, user_id):
        rows = self._query("SELECT * FROM users WHERE user_id=?", (user_id,))
        return rows[0] if rows else None

    def forget_device(self, device_id):
        self._exec("DELETE FROM devices WHERE device_id=?", (device_id,))

    # ---- housekeeping ----
    def purge(self, days):
        cutoff = time.time() - days * 86400
        for table in ("events", "logs", "seen"):
            self._exec(f"DELETE FROM {table} WHERE at < ?", (cutoff,))

    def clear_logs(self):
        self._exec("DELETE FROM logs")
