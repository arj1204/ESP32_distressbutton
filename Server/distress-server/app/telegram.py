"""Telegram delivery through a background queue.

One shared bot serves every user. Each alert goes to the caregiver chats linked to that user
(chat_ids passed to enqueue); caregivers can link themselves by messaging the bot (see poll loop).
A slow or unreachable Telegram never delays the reply to the device.
Each message is retried with backoff, Telegram's "too many requests" wait is respected,
and every attempt is written to the log. The bot token is never logged.
"""
import queue
import threading
import time

try:
    import httpx
except ImportError:          # lets the rest of the server be tested without httpx
    httpx = None

API = "https://api.telegram.org/bot{token}/{method}"
RETRIES = 4                  # attempts per chat
BACKOFF = [2, 5, 15]         # seconds between attempts


class TelegramError(Exception):
    pass


def call(token, method, data, timeout=10):
    """One Telegram API call. Raises TelegramError with a readable reason (never the token)."""
    if httpx is None:
        raise TelegramError("the httpx package is not installed")
    try:
        r = httpx.post(API.format(token=token, method=method), data=data, timeout=timeout)
    except httpx.HTTPError as e:
        raise TelegramError(f"cannot reach Telegram ({type(e).__name__})") from None
    try:
        body = r.json()
    except ValueError:
        body = {}
    if r.status_code == 200 and body.get("ok"):
        return body.get("result")
    reason = body.get("description") or f"HTTP {r.status_code}"
    err = TelegramError(reason)
    err.status = r.status_code
    err.retry_after = (body.get("parameters") or {}).get("retry_after")
    raise err


def explain(e):
    """Turn Telegram's error into advice."""
    msg = str(e)
    low = msg.lower()
    if "unauthorized" in low or getattr(e, "status", None) == 401:
        return msg + " - the bot token is wrong or was revoked. Get it again from @BotFather."
    if "chat not found" in low:
        return msg + " - wrong chat ID, or that person has not pressed Start in the bot yet."
    if "blocked by the user" in low:
        return msg + " - this person blocked the bot."
    return msg


class Telegram:
    def __init__(self, get_settings, log, on_command=None):
        self.get_settings = get_settings     # returns the current settings dict
        self.log = log                       # log(level, message, device_id=None, event_id=None)
        self.on_command = on_command         # on_command(chat_id, text, sender_name) -> reply text or None
        self.q = queue.Queue()
        self.last_error = None
        self.last_ok_at = None
        self.bot_username = None             # known once the token has been checked
        threading.Thread(target=self._worker, name="telegram", daemon=True).start()
        if on_command:
            threading.Thread(target=self._poll, name="telegram-poll", daemon=True).start()

    def configured(self):
        t = self.get_settings()
        has_chat = any(c["chat_ids"] for c in t["caregivers"].values())
        return bool(t["telegram"]["enabled"] and t["telegram"]["bot_token"] and has_chat)

    def enqueue(self, text, silent=False, done=None, device_id=None, event_id=None, chat_ids=None):
        """Queue a message for exactly these chats.
        done(summary_text) is called when finished."""
        self.q.put((text, silent, done, device_id, event_id, chat_ids))

    def _worker(self):
        while True:
            text, silent, done, dev, evt, chats = self.q.get()
            try:
                summary = self._deliver(text, silent, dev, evt, chats)
            except Exception as e:                       # never let the worker die
                summary = "error"
                self.log("error", f"Telegram worker error: {type(e).__name__}", dev, evt)
            if done:
                try:
                    done(summary)
                except Exception:
                    pass

    def _deliver(self, text, silent, dev, evt, chats=None):
        t = self.get_settings()["telegram"]
        if not t["enabled"]:
            return "disabled"
        chats = chats or []
        if not t["bot_token"] or not chats:
            self.log("warn", "Alert not sent: no bot token, or no caregiver chat ID for this user", dev, evt)
            return "not configured"
        sent = 0
        for chat in chats:
            if self._send_with_retry(t["bot_token"], chat, text, silent, dev, evt):
                sent += 1
        return f"sent {sent}/{len(chats)}"

    def _send_with_retry(self, token, chat, text, silent, dev, evt):
        data = {"chat_id": chat, "text": text, "disable_notification": "true" if silent else "false"}
        for attempt in range(1, RETRIES + 1):
            try:
                call(token, "sendMessage", data)
                self.last_ok_at = time.time()
                self.last_error = None
                self.log("info", f"Sent to chat {chat}" + (" (silent)" if silent else ""), dev, evt)
                return True
            except TelegramError as e:
                status = getattr(e, "status", None)
                permanent = status in (400, 401, 403, 404)       # retrying will not help
                self.last_error = {"at": time.time(), "chat": chat, "reason": explain(e)}
                last = permanent or attempt == RETRIES
                self.log("error" if last else "warn",
                         f"Chat {chat}: {explain(e)}" + ("" if last else f" (attempt {attempt}, retrying)"),
                         dev, evt)
                if last:
                    return False
                wait = getattr(e, "retry_after", None) or BACKOFF[min(attempt - 1, len(BACKOFF) - 1)]
                time.sleep(min(int(wait), 60))
        return False

    def test(self, token=None, chat_ids=None):
        """Synchronous check for the dashboard's Test button. Returns a result per step."""
        cfg = self.get_settings()
        t = cfg["telegram"]
        token = token or t["bot_token"]
        if chat_ids is None:                 # every caregiver chat, each once
            chat_ids = []
            for c in cfg["caregivers"].values():
                chat_ids += [x for x in c["chat_ids"] if x not in chat_ids]
        if not token:
            return {"ok": False, "bot": None, "results": [], "error": "No bot token set."}
        try:
            me = call(token, "getMe", {})
        except TelegramError as e:
            return {"ok": False, "bot": None, "results": [], "error": explain(e)}
        bot = "@" + me.get("username", "?")
        self.bot_username = me.get("username")
        if not chat_ids:
            return {"ok": False, "bot": bot, "results": [], "error": "Token works, but no chat IDs are set."}
        results = []
        for chat in chat_ids:
            try:
                call(token, "sendMessage", {"chat_id": chat,
                                            "text": "✅ Test message from the distress server. Alerts will arrive here."})
                results.append({"chat": chat, "ok": True})
            except TelegramError as e:
                results.append({"chat": chat, "ok": False, "reason": explain(e)})
        ok = all(r["ok"] for r in results)
        self.log("info" if ok else "error",
                 f"Test message via {bot}: " + ", ".join(f"{r['chat']} {'ok' if r['ok'] else 'FAILED'}" for r in results))
        return {"ok": ok, "bot": bot, "results": results, "error": None}

    # ---------- incoming messages: caregivers link themselves to a user ----------
    def _poll(self):
        """Long-polls the bot for messages (works behind a home router, no webhook needed)
        and hands each text to on_command, then sends back the reply."""
        offset, token_seen, warned_conflict = None, None, False
        while True:
            t = self.get_settings()["telegram"]
            token = t["bot_token"]
            if not (t["enabled"] and token):
                self.bot_username, token_seen, offset = None, None, None
                time.sleep(5)
                continue
            try:
                if token != token_seen:                      # new or changed token
                    self.bot_username = call(token, "getMe", {}).get("username")
                    token_seen, offset, warned_conflict = token, None, False
                data = {"timeout": 25, "allowed_updates": '["message"]'}
                if offset is not None:
                    data["offset"] = offset
                updates = call(token, "getUpdates", data, timeout=35) or []
                warned_conflict = False
            except TelegramError as e:
                if getattr(e, "status", None) == 409:          # a webhook or another program is reading the bot
                    if not warned_conflict:
                        self.log("warn", "Caregivers cannot link themselves: another program or a webhook is "
                                         "already reading this bot's messages. " + str(e))
                        warned_conflict = True
                    time.sleep(30)
                else:
                    time.sleep(10)
                continue
            except Exception:
                time.sleep(10)
                continue
            for u in updates:
                offset = u["update_id"] + 1
                try:
                    self._handle_update(token, u)
                except Exception as e:                        # one bad message must not stop the loop
                    self.log("error", f"Bot message error: {type(e).__name__}")

    def _handle_update(self, token, u):
        m = u.get("message") or {}
        text = m.get("text")
        chat = (m.get("chat") or {}).get("id")
        if not text or chat is None:
            return
        who = (m.get("from") or {}).get("first_name") or "someone"
        reply = self.on_command(str(chat), text, who)
        if reply:
            try:
                call(token, "sendMessage", {"chat_id": chat, "text": reply})
            except TelegramError as e:
                self.log("warn", f"Could not answer chat {chat}: {explain(e)}")
