"""Pretend to be the ESP32, to test the server without hardware.

Examples (run from this folder, with the server running):
    python simulate_device.py                  one press of button 1
    python simulate_device.py --type 5         one "I'm okay"
    python simulate_device.py --user-id u1 --user-name Grandma --message "Please come"
    python simulate_device.py --duplicate      same event twice (second should say duplicate)
    python simulate_device.py --bad-key        wrong key (should be refused, BAD KEY row)
    python simulate_device.py --malformed      broken body (should be refused with 422)
    python simulate_device.py --all            all of the above
    python simulate_device.py --url http://192.168.1.20:8000   test over the WiFi address

The key is read from data/settings.json unless you pass --key.
Uses only the standard library.
"""
import argparse
import json
import time
import urllib.error
import urllib.request
from pathlib import Path

SETTINGS = Path(__file__).resolve().parent / "data" / "settings.json"


def post(url, key, body):
    data = body if isinstance(body, bytes) else json.dumps(body).encode()
    req = urllib.request.Request(url + "/api/alert", data=data, method="POST",
                                 headers={"Content-Type": "application/json", "X-API-Key": key})
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return r.status, r.read().decode()
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode()
    except urllib.error.URLError as e:
        return None, f"cannot reach the server ({e.reason})"


def alert(device, type_, event_id=None, user_id=None, user_name=None, message=None):
    a = {"device_id": device, "event_id": event_id or f"sim-{int(time.time() * 1000)}",
         "ts": int(time.time()), "battery_mv": 3950, "rssi": -58, "type": type_}
    for k, v in (("user_id", user_id), ("user_name", user_name), ("message", message)):
        if v:
            a[k] = v
    return a


def check(name, got, expect_status, expect_text=None):
    status, text = got
    ok = status == expect_status and (expect_text is None or expect_text in text)
    print(f"{'PASS' if ok else 'FAIL'}  {name}: HTTP {status} {text}")
    return ok


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--url", default=None, help="server address (default: this PC)")
    ap.add_argument("--key", default=None)
    ap.add_argument("--device", default="dev1")
    ap.add_argument("--type", type=int, default=1)
    ap.add_argument("--user-id", default=None, help="user ID the ESP32 would send (from its config.txt)")
    ap.add_argument("--user-name", default=None)
    ap.add_argument("--message", default=None)
    ap.add_argument("--duplicate", action="store_true")
    ap.add_argument("--bad-key", action="store_true")
    ap.add_argument("--malformed", action="store_true")
    ap.add_argument("--all", action="store_true")
    args = ap.parse_args()

    s = json.loads(SETTINGS.read_text(encoding="utf-8")) if SETTINGS.exists() else {}
    url = args.url or f"http://127.0.0.1:{s.get('server', {}).get('port', 8000)}"
    key = args.key or s.get("device_api_key", "")
    if not key:
        print("No device key: pass --key, or set one in the dashboard (Settings > Security).")
        return

    who = dict(user_id=args.user_id, user_name=args.user_name, message=args.message)
    results = []
    if not (args.duplicate or args.bad_key or args.malformed) or args.all:
        results.append(check(f"press type {args.type}", post(url, key, alert(args.device, args.type, **who)), 200, "ok"))
    if args.duplicate or args.all:
        a = alert(args.device, args.type, **who)
        results.append(check("first send", post(url, key, a), 200, '"ok"'))
        results.append(check("same event again", post(url, key, a), 200, "duplicate"))
    if args.bad_key or args.all:
        results.append(check("wrong key", post(url, "wrong-key-123", alert(args.device, args.type, **who)), 401))
    if args.malformed or args.all:
        results.append(check("missing fields", post(url, key, {"device_id": args.device}), 422))
        results.append(check("not JSON", post(url, key, b"hello"), 422))
    print(f"\n{sum(results)}/{len(results)} passed. Check the dashboard to see them appear.")


if __name__ == "__main__":
    main()
