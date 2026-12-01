"""Distress button server: device API + dashboard.

Device endpoints (reachable from the WiFi):   POST /api/alert, GET /api/hello, GET /api/health
Dashboard and its API (this PC only):         everything else

Normally started by launcher.py (double-click start.bat). For development you can also run:
    python main.py
"""
import asyncio
import os
import secrets
import socket
import sys
import threading
from contextlib import asynccontextmanager
from typing import Optional

import uvicorn
from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from pydantic import BaseModel

from app import autostart, settings
from app.core import Core
from app.settings import BASE_DIR, Invalid

core = Core()
CSRF = secrets.token_urlsafe(32)                 # new every start; the dashboard fetches it
DEVICE_PATHS = {"/api/alert", "/api/hello", "/api/health"}
LOOPBACK = {"127.0.0.1", "::1"}
EXIT_RESTART = 3                                 # tells launcher.py to start us again
server = None                                    # the running uvicorn server
exit_code = 0


@asynccontextmanager
async def lifespan(app):
    core.hub.attach(asyncio.get_running_loop())
    s = settings.get()
    core.log("SERVER", "info", f"Server started on port {s['server']['port']} "
                               f"({'reachable from WiFi' if s['server']['bind'] == '0.0.0.0' else 'this PC only'})")
    if not s["device_api_key"]:
        core.log("SERVER", "warn", "No device key set, so every alert will be rejected. Set one in Settings > Security.")
    if s["server"]["mdns"] and s["server"]["bind"] == "0.0.0.0":
        await core.announcer.start(s["server"]["port"], s["server"]["announce_ip"])
    yield
    await core.announcer.stop()
    core.shutdown()
    core.log("SERVER", "info", "Server stopped")


app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)


# ---------- Who may use what ----------
@app.middleware("http")
async def guard(request: Request, call_next):
    """Devices may only use the device endpoints. The dashboard only works from this PC,
    and changes need the CSRF token, so other websites you visit cannot change settings."""
    if request.url.path in DEVICE_PATHS:
        return await call_next(request)
    port = settings.get()["server"]["port"]
    allowed_hosts = {f"127.0.0.1:{port}", f"localhost:{port}", f"[::1]:{port}"}
    if request.client is None or request.client.host not in LOOPBACK \
            or request.headers.get("host", "") not in allowed_hosts:
        return JSONResponse({"detail": "the dashboard is only available on this PC"}, status_code=403)
    if request.method not in ("GET", "HEAD"):
        origin = request.headers.get("origin")
        if origin and origin not in {f"http://{h}" for h in allowed_hosts}:
            return JSONResponse({"detail": "bad origin"}, status_code=403)
        if not secrets.compare_digest(request.headers.get("x-csrf", ""), CSRF):
            return JSONResponse({"detail": "page is out of date, reload it"}, status_code=403)
    return await call_next(request)


@app.exception_handler(Invalid)
async def invalid_setting(request, exc):
    return JSONResponse({"detail": str(exc)}, status_code=400)


# ---------- Device API (unchanged from the original main.py) ----------
class Alert(BaseModel):
    device_id: str
    event_id: str
    ts: int
    battery_mv: int
    rssi: Optional[int] = None
    type: int
    # New, optional: older firmware that does not send them keeps working (device_id is then the user ID).
    user_id: Optional[str] = None
    user_name: Optional[str] = None
    user_info: Optional[str] = None      # what the current firmware calls the user's name
    location: Optional[str] = None
    message: Optional[str] = None


@app.get("/api/health")
def health():
    return {"service": "distress", "ok": True}


@app.get("/api/hello")
def hello(nonce: str = ""):
    """Key check for devices that found us automatically (HMAC of the nonce; the key is never sent)."""
    proof = core.hello_proof(nonce)
    if proof is None:
        raise HTTPException(status_code=400, detail="bad request")
    return {"service": "distress", "proof": proof}


@app.post("/api/alert")
def receive_alert(a: Alert, request: Request, x_api_key: str = Header(None)):
    if len(a.device_id) > 64 or len(a.event_id) > 64:
        raise HTTPException(status_code=400, detail="device_id and event_id must be at most 64 characters")
    code, body = core.handle_alert(a.model_dump(), x_api_key, request.client.host if request.client else "?")
    if code != 200:
        raise HTTPException(status_code=code, detail=body["detail"])
    return body


# ---------- Dashboard ----------
@app.get("/")
def dashboard():
    return FileResponse(BASE_DIR / "static" / "index.html", headers={"Cache-Control": "no-store"})


def full_state():
    s = settings.get()
    return {
        "csrf": CSRF,
        "status": core.status(),
        "settings": settings.public(s),
        "events": core.db.events(200),
        "logs": core.db.logs(1000),
        "devices": core.devices(),
        "users": core.users(),
        "autostart": {"supported": autostart.supported(), "enabled": autostart.enabled()},
    }


@app.get("/api/state")
def state():
    return full_state()


@app.get("/api/status")
def status():
    return core.status()


@app.get("/api/stream")
async def stream(request: Request):
    """Live updates: events, log lines, device status."""
    async def gen():
        q = core.hub.subscribe()
        try:
            yield "retry: 2000\n\n"
            while not await request.is_disconnected():
                try:
                    msg = await asyncio.wait_for(q.get(), timeout=15)
                    yield f"data: {msg}\n\n"
                except asyncio.TimeoutError:
                    yield ": keep-alive\n\n"
        finally:
            core.hub.unsubscribe(q)
    return StreamingResponse(gen(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})


@app.post("/api/settings")
async def save_settings(request: Request):
    changes = await request.json()
    if not isinstance(changes, dict):
        raise Invalid("expected a JSON object")
    clean, restart = settings.validate(changes, settings.get())
    if "startup" in clean and "autostart" in clean["startup"]:
        try:
            autostart.set_enabled(clean["startup"]["autostart"])
        except Exception as e:
            raise Invalid(f"could not change start-with-Windows: {e}")
    new = settings.update(clean)
    if restart:
        core.restart_pending = True
    what = ", ".join(sorted(clean))
    if "device_api_key" in clean:
        what = what.replace("device_api_key", "device key")
    core.log("SERVER", "info", f"Settings changed: {what}" + (" (restart needed)" if restart else ""))
    core.hub.publish("settings", settings.public(new))
    core.hub.publish("status", core.status())
    return {"settings": settings.public(new), "restart_needed": core.restart_pending}


@app.post("/api/key/rotate")
def rotate_key():
    key = settings.new_device_key()
    settings.update({"device_api_key": key})
    core.log("SERVER", "warn", "Device key replaced. Devices using the old key will be rejected until reflashed.")
    core.hub.publish("settings", settings.public(settings.get()))
    return {"key": key}                         # the only time the full key is sent to the browser


@app.post("/api/telegram/test")
def telegram_test():
    result = core.telegram.test()
    core.hub.publish("status", core.status())
    return result


@app.post("/api/simulate")
async def simulate(request: Request):
    body = await request.json()
    type_ = int(body.get("type", 7))
    device_id = str(body.get("device_id") or "dashboard-test")[:64]
    user_id = settings.clean_user_id(body.get("user_id") or "") or None
    row = core.db.user(user_id) if user_id else None
    message = str(body.get("message") or "")[:500] or None
    if not settings.get()["device_api_key"]:
        raise Invalid("set a device key first (Settings > Security)")
    code, result = core.simulate(type_, device_id, user_id, (row or {}).get("user_name"), message)
    return result


@app.post("/api/logs/clear")
def clear_logs():
    core.db.clear_logs()
    core.log("SERVER", "info", "Log cleared")
    return {"ok": True}


@app.post("/api/devices/forget")
async def forget_device(request: Request):
    body = await request.json()
    core.db.forget_device(str(body.get("device_id", "")))
    core.hub.publish("devices", core.devices())
    return {"ok": True}


_stopping = False


def _shutdown(code):
    """Stop after the reply is sent. The first restart/stop request wins."""
    global exit_code, _stopping
    if _stopping:
        return
    _stopping, exit_code = True, code
    threading.Timer(0.5, lambda: setattr(server, "should_exit", True)).start()


@app.post("/api/server/restart")
def restart():
    core.log("SERVER", "info", "Restarting...")
    _shutdown(EXIT_RESTART)
    return {"ok": True}


@app.post("/api/server/stop")
def stop():
    core.log("SERVER", "info", "Stopping (use start.bat to start again)")
    _shutdown(0)
    return {"ok": True}


# ---------- Start ----------
def port_free(host, port):
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    if sys.platform != "win32":
        # Same as uvicorn: ignore connections from the previous run that are still closing.
        # (Not on Windows, where this flag would let two servers share the port.)
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    try:
        s.bind((host, port))
        return True
    except OSError:
        return False
    finally:
        s.close()


def run():
    global server
    s = settings.get()["server"]
    if not port_free(s["bind"], s["port"]):
        print(f"ERROR: port {s['port']} is already in use by another program. "
              f"Close it, or change the port in data/settings.json.", flush=True)
        sys.exit(2)
    config = uvicorn.Config(app, host=s["bind"], port=s["port"], log_level="warning")
    server = uvicorn.Server(config)
    server.run()
    sys.exit(exit_code)


if __name__ == "__main__":
    os.chdir(BASE_DIR)
    run()
