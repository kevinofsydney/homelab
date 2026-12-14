"""Single-use Home Assistant trial proposals. No local HA access or HA API token."""
import hashlib
import hmac
import json
import os
import re
import secrets
import socket
import subprocess
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from selectors import DefaultSelector, EVENT_READ
from urllib.parse import parse_qs

ACTIONS = {"test": "Test approval only (no device action)"}
for item in ("entrance1", "entrance2", "bedroom_lamp", "study_lamp", "lounge_lamp",
             "bedroom_fan", "lounge_fan"):
    for mode in ("on", "off"):
        ACTIONS[item + "_" + mode] = f"Turn {item.replace('_', ' ')} {mode.upper()}"
    if not item.endswith("_fan"):
        ACTIONS[item + "_reload"] = "Reload LIFX integration for " + item.replace("_", " ")
ACTIONS["apple_tv_reload"] = "Reload the lounge Apple TV integration"


class Gate:
    def __init__(self, deadline):
        self.deadline = deadline
        self.request = None
        self.next_at = 0
        self.tested = False

    def change(self, state):
        self.request["state"] = state
        print(int(time.time()), self.request["id"], self.request["action"], state, flush=True)

    def current(self, now):
        r = self.request
        if r and r["state"] in ("pending", "approved", "claimed") and now >= r["until"]:
            self.change("expired" if r["state"] != "claimed" else "unconfirmed")
        return r

    def propose(self, action, now):
        r = self.current(now)
        if action != "test" and not self.tested:
            return None
        if (action not in ACTIONS or now >= self.deadline or now < self.next_at
                or (r and r["state"] in ("pending", "approved", "claimed"))):
            return None
        self.next_at = now + 30
        self.request = dict(action=action, id=secrets.token_hex(12),
                            until=min(now + 120, self.deadline), nonce=secrets.token_hex(24))
        self.change("pending")
        return self.request["id"]

    def decide(self, rid, nonce, choice, now):
        r = self.current(now)
        if not (r and r["id"] == rid and r["state"] == "pending"
                and secrets.compare_digest(r["nonce"], nonce)
                and choice in ("approve", "deny")):
            return False
        self.change("approved" if choice == "approve" else "denied")
        return True

    def take(self, now):
        r = self.current(now)
        if not r or r["state"] != "approved" or r["until"] - now < 2:
            return "none"
        self.change("claimed")
        return f'{r["id"]}:{r["action"]}:{r["until"]}'

    def ack(self, rid, now):
        r = self.current(now)
        if r and r["id"] == rid and r["state"] == "claimed":
            self.change("completed")
            if r["action"] == "test":
                self.tested = True


def identity(ip, role):
    try:
        node = json.loads(subprocess.check_output(
            ["/usr/bin/tailscale", "whois", "--json", ip], timeout=2,
            stderr=subprocess.DEVNULL))["Node"]
        if role == "agent":
            return (node["StableID"] == os.environ["AGENT_NODE"]
                    and "tag:hermes" in (node.get("Tags") or []))
        return (role == "owner" and not node.get("Tags")
                and str(node["User"]) == os.environ["OWNER_ID"]
                and node["StableID"] != os.environ["AGENT_NODE"])
    except (KeyError, OSError, ValueError, subprocess.SubprocessError, TypeError):
        return False


class Endpoint(HTTPServer):
    def __init__(self, role, host, port, device, peer=None):
        self.role, self.peer = role, peer
        super().__init__((host, port), Handler, bind_and_activate=False)
        self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_BINDTODEVICE, device.encode())
        self.server_bind()
        self.server_activate()

    def verify_request(self, request, client):
        request.settimeout(2)
        return not self.peer or client[0] == self.peer


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def reply(self, code, text="", html=False):
        body = text.encode()
        self.send_response(code)
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy",
                         "default-src 'none'; frame-ancestors 'none'; form-action 'self'; style-src 'unsafe-inline'")
        self.send_header("Content-Type", ("text/html" if html else "text/plain") + "; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        self.dispatch(False)

    def do_POST(self):
        self.dispatch(True)

    def dispatch(self, post):
        role = self.server.role
        if role != "pull" and not identity(self.client_address[0], role):
            return self.reply(403, "Access denied")
        raw = ""
        if post:
            length = self.headers.get("Content-Length", "")
            if not re.fullmatch("[0-9]{1,3}", length) or self.headers.get("Transfer-Encoding"):
                return self.reply(400)
            raw = self.rfile.read(int(length)).decode("ascii", errors="replace")
        now = int(time.time())
        if now >= gate.deadline:
            return self.reply(410)
        if role == "pull":
            if not post or self.path != "/poll":
                return self.reply(404)
            result = exchange(raw, now)
            return self.reply(200, result) if result else self.reply(403)
        if role == "agent" and post and self.path == "/propose":
            if raw not in ACTIONS:
                return self.reply(400, "Unknown action")
            if raw != "test" and not gate.tested:
                return self.reply(409, "Test approval required")
            rid = gate.propose(raw, now)
            if not rid:
                return self.reply(409, "Busy or rate limited")
            return self.reply(201, f"{rid} {origin}/review/{rid}")
        r = gate.current(now)
        if not r:
            return self.reply(404)
        rid = r["id"]
        if role == "agent" and not post and self.path == "/result/" + rid:
            return self.reply(200, r["state"])
        if role != "owner" or self.path != "/review/" + rid:
            return self.reply(404)
        if self.headers.get("Host") != origin[7:]:
            return self.reply(403)
        if post:
            fields = parse_qs(raw, keep_blank_values=True)
            if (self.headers.get("Origin") != origin or set(fields) != {"nonce", "decision"}
                    or any(len(v) != 1 for v in fields.values())
                    or not fields["nonce"][0].isascii()
                    or not gate.decide(rid, fields["nonce"][0], fields["decision"][0], now)):
                return self.reply(403, "Invalid, expired or already decided")
        action = ACTIONS[r["action"]]
        page = f"""<!doctype html><meta name="viewport" content="width=device-width,initial-scale=1">
        <title>Home Assistant approval</title><style>body{{font:18px system-ui;margin:9vh auto;
        padding:1rem;max-width:26rem;background:#f1f5f9;color:#122235}}button{{padding:1em;
        font:inherit;border:0;border-radius:10px;background:#105d52;color:white;margin-right:1em}}
        button:last-child{{background:#475569}}</style><p>HOME ASSISTANT · TRIAL</p>
        <h1>{action}</h1><p>Request {rid[:8]} · {r['state']}</p>"""
        if r["state"] == "pending":
            page += f"""<p>Approve once only if this matches your request.
            Expires in {r['until'] - now} seconds.</p><form method="post">
            <input type="hidden" name="nonce" value="{r['nonce']}">
            <button name="decision" value="approve">Approve once</button>
            <button name="decision" value="deny">Deny</button></form>"""
        else:
            page += "<p>Ask Hermes for the result. A completed call does not prove the physical state.</p>"
        self.reply(200, page, True)


def mac(text):
    return hmac.new(key, text.encode(), hashlib.sha256).hexdigest()


seen = {}


def exchange(raw, now):
    if not re.fullmatch(r"[0-9]{10}:[a-f0-9]{32}:(?:poll|[a-f0-9]{24}):[a-f0-9]{64}", raw):
        return None
    content, sig = raw.rsplit(":", 1)
    stamp, nonce, op = content.split(":")
    if abs(now - int(stamp)) > 10 or not hmac.compare_digest(mac("request:" + content), sig):
        return None
    for n in list(seen):
        if seen[n] < now:
            del seen[n]
    if nonce in seen:
        return None
    seen[nonce] = now + 25
    if op == "poll":
        result = gate.take(now)
    else:
        gate.ack(op, now)
        result = "ack"
    return result + ":" + mac("response:" + content + ":" + result)


if __name__ == "__main__":
    gate = Gate(int(os.environ["EXPIRES"]))
    if time.time() >= gate.deadline:
        raise SystemExit(0)
    with open(os.environ["CREDENTIALS_DIRECTORY"] + "/key", "rb") as f:
        key = f.read()
    if len(key) != 32:
        raise ValueError("Wrong key length")
    ts = os.environ["TS_IP"]
    origin = f"http://{ts}:2288"
    selector = DefaultSelector()
    for server in [Endpoint("agent", ts, 2287, "tailscale0", os.environ["HERMES_IP"]),
                   Endpoint("owner", ts, 2288, "tailscale0"),
                   Endpoint("pull", os.environ["LAN_IP"], 2289, os.environ["LAN_IF"], os.environ["HA_IP"])]:
        selector.register(server, EVENT_READ)
    while time.time() < gate.deadline:
        for event, _ in selector.select(1):
            event.fileobj.handle_request()
        gate.current(int(time.time()))
