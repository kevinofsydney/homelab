#!/usr/bin/python3
"""Daily check for out-of-date critical software on the Proxmox host and every running VM.

Runs on the Proxmox host as root (update-watch.timer). Guests are read through the QEMU guest
agent, so they need no credentials or network access for this. It reports, through the existing
Proxmox Telegram alerts target (notification type `update-watch`):

- critical packages with an update pending for 2+ days: anything from a -security pocket, and
  the watchlist below (Tailscale, Docker, SSH, OpenSSL, sudo, systemd, the kernel, Proxmox);
- a reboot that has been pending for 3+ days;
- a newer release of a known container app (n8n, Immich, Paperless, Uptime Kuma) than the one
  running, from the project's latest GitHub release;
- a VM it could not read;
- what each VM's weekly image auto-updater (scripts/auto-update-images.py) updated in the last
  day, and any update it had to roll back in the last week.

It alerts when that list changes, and repeats an unchanged list weekly. --dry-run prints the
message instead of sending it. State lives in /var/lib/update-watch/state.json.
"""

from __future__ import annotations

import argparse
import json
from datetime import datetime
import re
import socket
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

STATE = Path('/var/lib/update-watch/state.json')
PACKAGE_GRACE_DAYS = 2  # unattended-upgrades gets a chance first
REBOOT_GRACE_DAYS = 3
REPEAT_DAYS = 7
WATCHLIST = re.compile(
    r'^(tailscale|docker-ce|docker-ce-cli|containerd\.io|docker-compose-plugin|docker-buildx-plugin'
    r'|openssh-server|openssh-client|openssl|libssl\S*|sudo|systemd|libc6|qemu-guest-agent'
    r'|linux-image-\S+|linux-generic\S*|proxmox-ve|pve-manager|proxmox-kernel-\S+|qemu-server'
    r'|pve-qemu-kvm|pve-firewall|proxmox-backup-client)$'
)
# Container image -> GitHub repository whose latest release is the current stable version.
APPS = {
    'n8nio/n8n': 'n8n-io/n8n',
    'immich-app/immich-server': 'immich-app/immich',
    'paperless-ngx/paperless-ngx': 'paperless-ngx/paperless-ngx',
    'louislam/uptime-kuma': 'louislam/uptime-kuma',
}
GUEST_SCRIPT = r"""
apt list --upgradable 2>/dev/null | tail -n +2
echo '---REBOOT'
test -e /var/run/reboot-required && stat -c %Y /var/run/reboot-required
echo '---IMAGES'
command -v docker >/dev/null && docker ps --format '{{.Image}}' 2>/dev/null
echo '---AUTOUPDATE'
cat /var/lib/homelab-auto-update/report.json 2>/dev/null
true
"""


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
    raw = run(['qm', 'guest', 'exec', vmid, '--timeout', '90', '--', 'sh', '-c', GUEST_SCRIPT], timeout=150)
    data = json.loads(raw)
    if data.get('exitcode') not in (0, None):
        raise RuntimeError(f"exit {data.get('exitcode')}: {data.get('err-data', '')[:200]}")
    return data.get('out-data', '')


def read_host() -> str:
    reboot = ''
    if Path('/var/run/reboot-required').exists():
        reboot = str(int(Path('/var/run/reboot-required').stat().st_mtime))
    upgradable = subprocess.run(['apt', 'list', '--upgradable'], capture_output=True, text=True).stdout
    return '\n'.join(upgradable.splitlines()[1:]) + f'\n---REBOOT\n{reboot}\n---IMAGES\n'


def parse(text: str) -> tuple[list[dict], int | None, list[str]]:
    packages, reboot_since, images = [], None, []
    section = 'apt'
    for line in text.splitlines():
        line = line.strip()
        if line in ('---REBOOT', '---IMAGES', '---AUTOUPDATE'):
            section = line[3:].lower()
            continue
        if not line:
            continue
        if section == 'apt':
            m = re.match(r'^([^/\s]+)/(\S+)\s+(\S+)\s+\S+(?:\s+\[upgradable from: (\S+)\])?', line)
            if m:
                packages.append({'name': m[1], 'suite': m[2], 'version': m[3], 'from': m[4]})
        elif section == 'reboot' and line.isdigit():
            reboot_since = int(line)
        elif section == 'images':
            images.append(line)
    return packages, reboot_since, images


AUTO_UPDATE_RECENT = 26 * 3600  # the weekly run shows in the next daily alert only
AUTO_UPDATE_FAILURE = 8 * 86400  # a rollback stays in the alert until the next weekly run


def auto_update_parts(text: str, now: int) -> list[str]:
    """Summarise the guest's auto-update report, if the ---AUTOUPDATE section has a recent one."""
    _, marker, rest = text.partition('---AUTOUPDATE')
    if not marker or not rest.strip():
        return []
    try:
        report = json.loads(rest.strip().splitlines()[0])
        age = now - datetime.fromisoformat(report['finished_at']).timestamp()
    except (ValueError, KeyError, TypeError, IndexError):
        return ['auto-update report unreadable']
    parts = []
    if report.get('updated') and age <= AUTO_UPDATE_RECENT:
        parts.append('auto-updated ' + ', '.join(report['updated']))
    if report.get('failed') and age <= AUTO_UPDATE_FAILURE:
        parts.append('auto-update FAILED: ' + '; '.join(report['failed']))
    return parts


def critical(pkg: dict) -> bool:
    return '-security' in pkg['suite'] or bool(WATCHLIST.match(pkg['name']))


def change(old: str | None, new: str) -> str:
    """'5:29.9.2-1~ubuntu.24.04~noble' -> '29.9.2'; the package revision only when that is what changed."""
    def clean(v: str) -> str:
        return re.sub(r'^\d+:', '', v).split('~')[0]
    if not old:
        return clean(new)
    a, b = clean(old), clean(new)
    ua, ub = a.split('-')[0].split('+')[0], b.split('-')[0].split('+')[0]
    return f'{ua}→{ub}' if ua != ub else f'{a}→{b}'


GROUPS = (
    ('Docker', re.compile(r'^(docker-|containerd\.io$)'), 'docker-ce'),
    ('kernel', re.compile(r'^(linux-|proxmox-kernel-)'), 'linux-image-'),
)


def summarise(pkgs: list[dict]) -> list[str]:
    """Watchlist packages, with Docker's and the kernel's packages folded into one entry each."""
    out, rest = [], list(pkgs)
    for label, pattern, main in GROUPS:
        members = [p for p in rest if pattern.match(p['name'])]
        if members:
            lead = next((p for p in members if p['name'].startswith(main)), members[0])
            out.append(f"{label} {change(lead['from'], lead['version'])}")
            rest = [p for p in rest if p not in members]
    out += [f"{p['name']} {change(p['from'], p['version'])}" for p in rest]
    return sorted(out, key=str.lower)


def version_tuple(text: str) -> tuple[int, ...] | None:
    m = re.search(r'(\d+(?:\.\d+)+)', text)
    return tuple(int(x) for x in m[1].split('.')) if m else None


def releases(repo: str, cache: dict) -> list[tuple[tuple[int, ...], bool]]:
    """(version, prerelease) for the project's recent GitHub releases; tags without a version are skipped."""
    if repo not in cache:
        req = urllib.request.Request(
            f'https://api.github.com/repos/{repo}/releases?per_page=40',
            headers={'Accept': 'application/vnd.github+json', 'User-Agent': 'homelab-update-watch'},
        )
        try:
            with urllib.request.urlopen(req, timeout=20) as resp:
                found = [(version_tuple(r.get('tag_name') or ''), bool(r.get('prerelease')))
                         for r in json.load(resp) if not r.get('draft')]
            cache[repo] = [(v, pre) for v, pre in found if v]
        except Exception:
            cache[repo] = []
    return cache[repo]


def newest_for(current: tuple[int, ...], found: list[tuple[tuple[int, ...], bool]]) -> tuple[int, ...] | None:
    """Newest stable release, or a newer patch in the line already installed even if it is a
    pre-release (n8n's 3.6.x was a pre-release while the homelab ran it)."""
    ok = [v for v, pre in found if not pre or v[:2] == current[:2]]
    return max(ok) if ok else None


def app_updates(images: list[str], cache: dict) -> list[str]:
    out = []
    for image in sorted(set(images)):
        ref = image.split('@', 1)[0]
        name, _, tag = ref.rpartition(':') if ':' in ref.split('/')[-1] else (ref, '', '')
        short = '/'.join(name.split('/')[-2:])
        repo = APPS.get(short)
        current = version_tuple(tag) if tag else None
        if not repo or not current:
            continue
        latest = newest_for(current, releases(repo, cache))
        if latest and latest > current:
            major = ' (new major version)' if latest[0] != current[0] else ''
            out.append(f"{short.split('/')[-1]} {'.'.join(map(str, current))} → {'.'.join(map(str, latest))}{major}")
    return out


def build_findings(state: dict, now: int, grace: bool = True) -> tuple[list[str], dict]:
    seen = state.get('first_seen', {})
    still_seen = {}
    lines = []
    cache: dict = {}
    targets = [('host', socket.gethostname().split('.')[0])] + guests()
    for vmid, name in targets:
        label = f'{name} ({vmid})' if vmid != 'host' else f'{name} (Proxmox host)'
        try:
            text = read_host() if vmid == 'host' else read_guest(vmid)
        except Exception as exc:
            lines.append(f'• {label}: could not check ({str(exc)[:120]})')
            continue
        packages, reboot_since, images = parse(text)
        key_pkgs, security = [], []
        for pkg in filter(critical, packages):
            key = f"{vmid}|{pkg['name']}|{pkg['version']}"
            first = seen.get(key, now)
            still_seen[key] = first
            if grace and now - first < PACKAGE_GRACE_DAYS * 86400:
                continue
            if WATCHLIST.match(pkg['name']):
                key_pkgs.append(pkg)
            else:
                security.append(pkg['name'])
        parts = []
        if key_pkgs:
            parts.append(', '.join(summarise(key_pkgs)))
        if security:
            names = ', '.join(sorted(security)[:4]) + (', …' if len(security) > 4 else '')
            parts.append(f'{len(security)} other security update(s) ({names})')
        if reboot_since and (not grace or now - reboot_since >= REBOOT_GRACE_DAYS * 86400):
            parts.append(f'reboot needed for {(now - reboot_since) // 86400} days')
        apps = app_updates(images, cache)
        if apps:
            parts.append('new app release: ' + ', '.join(apps))
        parts += auto_update_parts(text, now)
        if parts:
            lines.append(f'• {label}: ' + '; '.join(parts) + '.')
    return lines, still_seen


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
         'PVE::Notify::warning("update-watch", { summary => $ARGV[0] }, { type => "update-watch", hostname => $ARGV[1] })',
         message, socket.gethostname().split('.')[0]],
        check=True, timeout=60,
    )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    parser.add_argument('--dry-run', action='store_true', help='print the message; send nothing, keep state')
    parser.add_argument('--no-grace', action='store_true', help='with --dry-run: ignore the waiting periods')
    args = parser.parse_args()
    now = int(time.time())
    state = json.loads(STATE.read_text()) if STATE.exists() else {}
    lines, first_seen = build_findings(state, now, grace=not (args.dry_run and args.no_grace))
    signature = '\n'.join(sorted(lines))
    message = 'Homelab updates need attention\n' + '\n'.join(lines) if lines else ''
    due = bool(lines) and (signature != state.get('last_signature') or now - state.get('last_sent', 0) >= REPEAT_DAYS * 86400)
    if args.dry_run:
        print(message or 'Nothing needs attention.')
        print(f'(would send: {due})')
        return 0
    if due:
        send(ascii_safe(message)[:3500])
        state.update(last_signature=signature, last_sent=now)
    elif not lines:
        state.update(last_signature='', last_sent=0)
    state['first_seen'] = first_seen
    STATE.parent.mkdir(parents=True, exist_ok=True)
    STATE.write_text(json.dumps(state, indent=1))
    return 0


if __name__ == '__main__':
    sys.exit(main())
