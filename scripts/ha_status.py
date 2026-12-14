"""One-way trial telemetry. No HA credentials, disk storage or upstream requests."""
import json
import os
import socket
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer

DEVICES = "entrance1 entrance2 bedroom_lamp study_lamp lounge_lamp bedroom_fan lounge_fan kitchen_camera lounge_camera lighting".split()
BINARY = {"on", "off", "unknown", "unavailable"}
ALLOWED = {key: BINARY for key in DEVICES}
ALLOWED.update(player=BINARY | {"playing", "paused", "idle", "standby", "buffering"},
               sun={"below_horizon", "above_horizon", "unknown", "unavailable"},
               session={"idle", "manual", "playing", "paused", "unknown", "unavailable"})
LIMITS = {"brightness": 255, "last_trigger": 4102444800, "sample": 4102444800}


def validate(data, now):
    if not isinstance(data, dict) or set(data) != set(ALLOWED) | set(LIMITS):
        raise ValueError
    for key, choices in ALLOWED.items():
        if type(data[key]) is not str or data[key] not in choices:
            raise ValueError
    for key, limit in LIMITS.items():
        if type(data[key]) is not int or not 0 <= data[key] <= limit:
            raise ValueError
    if abs(data["sample"] - now) > 90:
        raise ValueError
    return data


def report(data, now):
    if not data:
        return {"overall": "waiting"}
    age = max(0, int(now - data["sample"]))
    if age > 180:
        return {"overall": "stale", "age_seconds": age}
    missing = [key for key in ALLOWED if data[key] in {"unknown", "unavailable"}]
    return {"overall": "degraded" if missing or data["lighting"] == "off" else "ok",
            "age_seconds": age, "unavailable": missing, "states": data}


class Endpoint(HTTPServer):
    def __init__(self, address, peer, device):
        self.peer = peer
        super().__init__(address, Handler, bind_and_activate=False)
        self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_BINDTODEVICE, device.encode())
        self.server_bind()
        self.server_activate()

    def verify_request(self, request, client):
        request.settimeout(3)
        return client[0] == self.peer


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def reply(self, code, data=None):
        body = json.dumps(data).encode() if data else b""
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        global latest
        if self.server is not ingest or self.path != "/sample":
            return self.reply(404)
        try:
            size = int(self.headers.get("Content-Length", "0"))
            if not 0 < size <= 2048 or self.headers.get("Transfer-Encoding"):
                raise ValueError
            data = validate(json.loads(self.rfile.read(size)), time.time())
            if latest and data["sample"] < latest["sample"]:
                raise ValueError
            latest = data
        except (ValueError, RecursionError):
            return self.reply(400)
        self.reply(204)

    def do_GET(self):
        if self.server is not read or self.path != "/status":
            return self.reply(404)
        self.reply(200, report(latest, time.time()))


if __name__ == "__main__":
    latest = None
    deadline = int(os.environ["EXPIRES"])
    if time.time() >= deadline:
        raise SystemExit(0)
    ingest = Endpoint((os.environ["LAN_IP"], 2286), os.environ["HA_IP"], os.environ["LAN_IF"])
    read = Endpoint((os.environ["TS_IP"], 2285), os.environ["HERMES_IP"], "tailscale0")
    threading.Thread(target=ingest.serve_forever, daemon=True).start()
    read.timeout = 1
    while time.time() < deadline:
        if not any(t.is_alive() and t.daemon for t in threading.enumerate()):
            raise RuntimeError("ingest listener stopped")
        read.handle_request()
