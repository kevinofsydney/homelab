#!/usr/bin/python3
"""Daily check that nothing in the homelab is reachable from the internet by accident.

Runs on the Proxmox host as root (exposure-watch.timer). It only reads, and reports through the
existing Proxmox Telegram alerts target (notification type `exposure-watch`):

- ports and known vulnerabilities that Shodan's free InternetDB has seen on the home public
  IPv4 and IPv6 addresses (and any global IPv6 address a running VM holds);
- port mappings that a device opened on the router through UPnP (Plex, the QNAP, a torrent
  client and games consoles all do this on their own);
- Tailscale Funnel turned on in any running VM;
- a check it could not complete.

It alerts when that list changes, repeats an unchanged list weekly and says once when it is
clear again. --dry-run prints the message instead of sending it. Expected exposures can be listed
in /etc/exposure-watch/allow.json, e.g. {"ports": [32400], "upnp": ["Plex Media Server"]}.
State lives in /var/lib/exposure-watch/state.json.

What it cannot see: a manual router port forward that no scanner has found yet (InternetDB is
refreshed roughly weekly), the router's own remote-management settings, and devices off the LAN.
"""

from __future__ import annotations

import argparse
import ipaddress
import json
import re
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path

STATE = Path('/var/lib/exposure-watch/state.json')
ALLOW = Path('/etc/exposure-watch/allow.json')
REPEAT_DAYS = 7
TAILSCALE_PORT = '41641'
UA = {'User-Agent': 'homelab-exposure-watch'}
IGD_SERVICES = (
    'urn:schemas-upnp-org:service:WANIPConnection:2',
    'urn:schemas-upnp-org:service:WANIPConnection:1',
    'urn:schemas-upnp-org:service:WANPPPConnection:1',
)
GUEST_SCRIPT = r"""
echo '---IPV6'
ip -6 -o addr show scope global 2>/dev/null | awk '{print $4}'
echo '---SERVE'
command -v tailscale >/dev/null && tailscale serve status --json 2>/dev/null
true
"""


# ---------- fetching ----------

def get(url: str, timeout: int = 20, data: bytes | None = None, headers: dict | None = None) -> bytes:
    req = urllib.request.Request(url, data=data, headers={**UA, **(headers or {})})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read()


def public_ips() -> dict[str, str]:
    """{'IPv4': addr, 'IPv6': addr}; a family the connection lacks is left out."""
    out = {}
    for label, url, family in (('IPv4', 'https://api.ipify.org', 4), ('IPv6', 'https://api6.ipify.org', 6)):
        try:
            addr = ipaddress.ip_address(get(url, timeout=10).decode().strip())
            if addr.version == family:
                out[label] = str(addr)
        except Exception:
            if family == 4:
                raise
    return out


def internetdb(ip: str) -> dict:
    """Shodan InternetDB record; an address Shodan has never seen gives an empty record."""
    try:
        return json.loads(get(f'https://internetdb.shodan.io/{ip}'))
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            return {}
        raise


# ---------- UPnP on the router ----------

def ssdp_locations(timeout: float = 3.0) -> list[str]:
    found = []
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
    sock.settimeout(timeout)
    try:
        # Send from the LAN address of the default route, not a VPN or bridge interface.
        probe = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        probe.connect(('192.0.2.1', 9))  # documentation address; connect() sends nothing
        lan = probe.getsockname()[0]
        probe.close()
        sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_IF, socket.inet_aton(lan))
        sock.bind((lan, 0))
        for target in ('urn:schemas-upnp-org:device:InternetGatewayDevice:1', 'ssdp:all'):
            msg = ('M-SEARCH * HTTP/1.1\r\nHOST: 239.255.255.250:1900\r\nMAN: "ssdp:discover"\r\n'
                   f'MX: 2\r\nST: {target}\r\n\r\n').encode()
            sock.sendto(msg, ('239.255.255.250', 1900))
        end = time.time() + timeout
        while time.time() < end:
            try:
                data, _ = sock.recvfrom(4096)
            except socket.timeout:
                break
            m = re.search(rb'(?im)^location:\s*(\S+)', data)
            if m and m[1].decode() not in found:
                found.append(m[1].decode())
    finally:
        sock.close()
    return found


def control_url(location: str) -> tuple[str, str] | None:
    """(control URL, service type) of the router's WAN connection service at this description URL."""
    try:
        root = ET.fromstring(get(location, timeout=5))
    except Exception:
        return None
    for svc in root.iter():
        if not svc.tag.endswith('service'):
            continue
        fields = {child.tag.split('}')[-1]: (child.text or '').strip() for child in svc}
        if fields.get('serviceType') in IGD_SERVICES and fields.get('controlURL'):
            return urllib.parse.urljoin(location, fields['controlURL']), fields['serviceType']
    return None


def soap(url: str, service: str, action: str, args: dict) -> dict:
    body = ''.join(f'<{k}>{v}</{k}>' for k, v in args.items())
    envelope = ('<?xml version="1.0"?><s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/" '
                's:encodingStyle="http://schemas.xmlsoap.org/soap/encoding/"><s:Body>'
                f'<u:{action} xmlns:u="{service}">{body}</u:{action}></s:Body></s:Envelope>').encode()
    raw = get(url, timeout=5, data=envelope, headers={
        'Content-Type': 'text/xml; charset="utf-8"', 'SOAPAction': f'"{service}#{action}"'})
    return {el.tag.split('}')[-1]: (el.text or '').strip() for el in ET.fromstring(raw).iter()}


def upnp_mappings() -> list[dict] | None:
    """Port mappings on the router, or None when no router answers UPnP (it is turned off)."""
    for location in ssdp_locations():
        found = control_url(location)
        if not found:
            continue
        url, service = found
        out = []
        for index in range(256):
            try:
                r = soap(url, service, 'GetGenericPortMappingEntry', {'NewPortMappingIndex': index})
            except urllib.error.HTTPError:
                break  # SOAP fault 713: no more entries
            out.append({'proto': r.get('NewProtocol', '?'), 'port': r.get('NewExternalPort', '?'),
                        'client': r.get('NewInternalClient', '?'), 'to': r.get('NewInternalPort', '?'),
                        'name': r.get('NewPortMappingDescription', ''), 'on': r.get('NewEnabled', '1')})
        return out
    return None


# ---------- guests ----------

def run(cmd: list[str], timeout: int = 120) -> str:
    return subprocess.run(cmd, check=True, capture_output=True, text=True, timeout=timeout).stdout


def guests() -> list[tuple[str, str]]:
    out = []
    for line in run(['qm', 'list']).splitlines()[1:]:
        parts = line.split()
        if len(parts) >= 3 and parts[2] == 'running':
            out.append((parts[0], parts[1]))
    return out


def read_guest(vmid: str) -> str:
    raw = run(['qm', 'guest', 'exec', vmid, '--timeout', '60', '--', 'sh', '-c', GUEST_SCRIPT], timeout=90)
    data = json.loads(raw)
    if data.get('exitcode') not in (0, None):
        raise RuntimeError(f"exit {data.get('exitcode')}: {data.get('err-data', '')[:200]}")
    return data.get('out-data', '')


def parse_guest(text: str) -> tuple[list[str], list[str]]:
    """(global IPv6 addresses, Funnel-enabled host:port entries) from GUEST_SCRIPT output."""
    v6, serve, section = [], [], None
    for line in text.splitlines():
        s = line.strip()
        if s in ('---IPV6', '---SERVE'):
            section = s[3:]
            continue
        if section == 'IPV6' and s:
            addr = ipaddress.ip_address(s.split('/')[0])
            if addr.is_global:
                v6.append(str(addr))
        elif section == 'SERVE':
            serve.append(line)
    funnel = []
    blob = '\n'.join(serve).strip()
    if blob:
        try:
            funnel = sorted(k for k, v in (json.loads(blob).get('AllowFunnel') or {}).items() if v)
        except (json.JSONDecodeError, AttributeError):
            funnel = []
    return v6, funnel


# ---------- findings ----------

def describe_internetdb(label: str, rec: dict, allow_ports: set[int]) -> list[str]:
    lines = []
    ports = sorted(p for p in rec.get('ports', []) if p not in allow_ports)
    if ports:
        hint = ''.join(f' ({HINTS[p]})' for p in ports if p in HINTS and len(ports) == 1)
        lines.append(f"• {label}: Shodan sees open port{'s' if len(ports) > 1 else ''} "
                     f"{', '.join(map(str, ports))}{hint}.")
    vulns = rec.get('vulns') or []
    if vulns:
        lines.append(f"• {label}: Shodan lists {len(vulns)} known vulnerabilit{'ies' if len(vulns) > 1 else 'y'} "
                     f"({', '.join(sorted(vulns)[:4])}{', …' if len(vulns) > 4 else ''}).")
    return lines


HINTS = {6881: 'BitTorrent', 51413: 'BitTorrent', 32400: 'Plex', 8080: 'web admin', 443: 'HTTPS',
         80: 'HTTP', 22: 'SSH', 8006: 'Proxmox', 445: 'SMB', 5000: 'NAS admin', 8443: 'HTTPS admin'}


def describe_upnp(maps: list[dict] | None, allow: set[str]) -> list[str]:
    if not maps:
        return []
    # Tailscale maps UDP to its WireGuard port 41641 for direct peer links; only tailnet peers
    # holding keys can use it, so it is expected rather than an exposure.
    shown = [m for m in maps if m['name'] not in allow
             and not (m['proto'].upper() == 'UDP' and m['to'] == TAILSCALE_PORT)]
    if not shown:
        return []
    items = [f"{m['proto']} {m['port']}→{m['client']}:{m['to']}" + (f" \"{m['name']}\"" if m['name'] else '')
             + ('' if m['on'] in ('1', 'true') else ' (disabled)') for m in shown[:6]]
    more = f', and {len(shown) - 6} more' if len(shown) > 6 else ''
    return [f"• Router: UPnP has opened {len(shown)} port mapping(s): {'; '.join(items)}{more}."]


def build_findings() -> list[str]:
    allow = json.loads(ALLOW.read_text()) if ALLOW.exists() else {}
    allow_ports, allow_upnp = set(allow.get('ports', [])), set(allow.get('upnp', []))
    lines: list[str] = []
    addresses: dict[str, str] = {}
    try:
        addresses = {f'Home {k}': v for k, v in public_ips().items()}
    except Exception as exc:
        lines.append(f'• Could not find the home public IP ({str(exc)[:100]}).')
    try:
        lines += describe_upnp(upnp_mappings(), allow_upnp)
    except Exception as exc:
        lines.append(f'• Router: could not read UPnP mappings ({str(exc)[:100]}).')
    try:
        targets = guests()
    except Exception as exc:
        targets = []
        lines.append(f'• Could not list VMs ({str(exc)[:100]}).')
    for vmid, name in targets:
        try:
            v6, funnel = parse_guest(read_guest(vmid))
        except Exception as exc:
            lines.append(f'• {name} ({vmid}): could not check ({str(exc)[:100]})')
            continue
        if funnel:
            lines.append(f"• {name} ({vmid}): Tailscale Funnel is on for {', '.join(funnel)}; that is public.")
        for addr in v6:
            if addr not in addresses.values():
                addresses[f'{name} ({vmid}) IPv6'] = addr
    for label, addr in addresses.items():
        try:
            lines += describe_internetdb(label, internetdb(addr), allow_ports)
        except Exception as exc:
            lines.append(f'• {label}: Shodan lookup failed ({str(exc)[:100]}).')
    return lines


ASCII = {'\u2022': '-', '\u2192': '->', '\u2026': '...', '\u2014': '-', '\u2013': '-'}


def ascii_safe(text: str) -> str:
    """Proxmox's notifier double-encodes UTF-8 on the way to Telegram ('\u2022' arrives as mojibake),
    so alerts are sent as plain ASCII."""
    for char, repl in ASCII.items():
        text = text.replace(char, repl)
    return text.encode('ascii', 'replace').decode('ascii')


def send(message: str) -> None:
    subprocess.run(
        ['perl', '-MPVE::Notify', '-e',
         'PVE::Notify::warning("exposure-watch", { summary => $ARGV[0] }, { type => "exposure-watch", hostname => $ARGV[1] })',
         message, socket.gethostname().split('.')[0]],
        check=True, timeout=60,
    )


def decide(lines: list[str], state: dict, now: int) -> tuple[str, dict]:
    """(message to send or '', new state). Alerts on change, weekly while unchanged, once when clear."""
    signature = '\n'.join(sorted(lines))
    if lines:
        due = signature != state.get('last_signature') or now - state.get('last_sent', 0) >= REPEAT_DAYS * 86400
        if due:
            return 'Homelab internet exposure needs a look\n' + '\n'.join(lines), {'last_signature': signature, 'last_sent': now}
        return '', state
    if state.get('last_signature'):
        return 'Homelab internet exposure: all clear again.', {'last_signature': '', 'last_sent': 0}
    return '', {'last_signature': '', 'last_sent': 0}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    parser.add_argument('--dry-run', action='store_true', help='print the message; send nothing, keep state')
    parser.add_argument('--upnp-only', action='store_true', help='print the router UPnP table and exit (any LAN machine)')
    args = parser.parse_args()
    if args.upnp_only:
        maps = upnp_mappings()
        print('No router answered UPnP (it is off).' if maps is None else json.dumps(maps, indent=1))
        return 0
    now = int(time.time())
    state = json.loads(STATE.read_text()) if STATE.exists() else {}
    lines = build_findings()
    message, new_state = decide(lines, state, now)
    if args.dry_run:
        print('\n'.join(lines) or 'Nothing is exposed.')
        print(f'(would send: {bool(message)})')
        return 0
    if message:
        send(ascii_safe(message)[:3500])
    STATE.parent.mkdir(parents=True, exist_ok=True)
    STATE.write_text(json.dumps(new_state, indent=1))
    return 0


if __name__ == '__main__':
    sys.exit(main())
