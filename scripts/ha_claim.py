"""Trial pull client executed by Home Assistant. Outputs only verified, fixed-format receipts."""
import hashlib
import hmac
import http.client
import json
from pathlib import Path
import re
import secrets
import sys
import time


def exchange(host, key, operation, deadline):
    now = int(time.time())
    if now >= deadline or not re.fullmatch("poll|[a-f0-9]{24}", operation):
        return ""
    content = f"{now}:{secrets.token_hex(16)}:{operation}"

    def mac(s):
        return hmac.new(key, s.encode(), hashlib.sha256).hexdigest()

    conn = http.client.HTTPConnection(host, 2289, timeout=3)
    try:
        conn.request("POST", "/poll", content + ":" + mac("request:" + content))
        response = conn.getresponse()
        if response.status != 200:
            raise ValueError
        value, sig = response.read(256).decode("ascii").rsplit(":", 1)
        if not hmac.compare_digest(mac("response:" + content + ":" + value), sig):
            raise ValueError
        if value in ("ack", "none"):
            return ""
        if operation != "poll" or not re.fullmatch("[a-f0-9]{24}:[a-z0-9_]+:[0-9]{10}", value):
            raise ValueError
        if int(time.time()) >= min(int(value.split(":")[2]), deadline):
            raise ValueError
        return value
    finally:
        conn.close()


if __name__ == "__main__":
    path = Path(__file__).parent
    cfg = json.loads((path / "ha_trial_peer.json").read_text())
    secret = (path / ".ha_trial_key").read_bytes()
    if len(secret) != 32:
        raise SystemExit(1)
    try:
        print(exchange(cfg["host"], secret, sys.argv[1], cfg["expires"]))
    except (ValueError, OSError, http.client.HTTPException):
        raise SystemExit("Trial approval exchange unavailable")
