#!/usr/bin/python3
"""Daily Telegram digest and urgent monitoring for the Proxmox maintenance fleet."""

from __future__ import annotations

import argparse
import base64
import http.client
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
SECURITY_OVERDUE_HOURS = 13
FLEET_ACTIVE_UNITS = ('fleet@images', 'fleet@docker', 'fleet@os', 'fleet@security')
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
# Time-boxed waivers for known-exploited container findings that have been
# reviewed, verified unexposed (when require_unexposed is True), and are
# awaiting an upstream stable release. Each entry matches an exact
# (service, id, library, version) tuple and expires automatically.
KEV_WAIVERS = (
    {
        'service': 'immich-machine-learning',
        'id': 'CVE-2026-48710',
        'library': 'starlette',
        'version': '0.50.0',
        'expires': '2027-01-13',
        'require_unexposed': True,
        'reason': 'No host port published and no Starlette auth middleware; '
                  'fixed upstream in Immich v4.0.0-rc.1 (starlette 1.10.0), awaiting stable v4.0.0.',
    },
)
GUEST_SCRIPT = r"""
apt list --upgradable 2>/dev/null | tail -n +2
echo '---REBOOT'
test -e /var/run/reboot-required && stat -c %Y /var/run/reboot-required
echo '---IMAGES'
command -v docker >/dev/null && docker ps --format '{{.Image}}' 2>/dev/null
echo '---AUTOUPDATE'
cat /var/lib/homelab-auto-update/report.json 2>/dev/null
echo
echo '---FLEET'
/usr/local/sbin/homelab-fleet report || echo '{}'
echo '---PORTS'
command -v docker >/dev/null && docker ps --format '{{.Label "com.docker.compose.service"}}|{{.Networks}}|{{.Ports}}' 2>/dev/null

true
"""


def fleet_running() -> bool:
    """Return True if any scheduled fleet maintenance unit is active or activating."""
    res = subprocess.run(
        ['systemctl', 'show', '--property=ActiveState', '--value', *FLEET_ACTIVE_UNITS],
        capture_output=True, text=True, timeout=30,
    )
    return any(line.strip() in ('active', 'activating', 'reloading') for line in res.stdout.splitlines())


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
    if not data.get('exited') or data.get('exitcode') != 0 or data.get('out-truncated'):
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
            if label == 'Docker' and not any(p['name'] == main for p in members):
                continue
            lead = next((p for p in members if p['name'] == main or
                         label == 'kernel' and p['name'].startswith(main)), members[0])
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


def field(path, key):
    # Only consume the existing alerts target. Never log or persist a second credential.
    active = False
    for line in Path(path).read_text().splitlines():
        if line and not line[0].isspace():
            active = line == 'webhook: telegram-alerts'
        if active and line.strip().startswith(key):
            return line.strip()[len(key):]
    raise RuntimeError('Telegram target incomplete')


def send(message):
    body = json.loads(base64.b64decode(field('/etc/pve/notifications.cfg', 'body ')))
    token = base64.b64decode(field('/etc/pve/priv/notifications.cfg', 'secret name=token,value=')).decode()
    if not re.fullmatch(r'[0-9]+:[\w-]+', token):
        raise RuntimeError('invalid Telegram target')
    conn = http.client.HTTPSConnection('api.telegram.org', timeout=25)
    try:
        payload = json.dumps({'chat_id': body['chat_id'], 'text': message[:3600],
                              'disable_web_page_preview': True})
        conn.request('POST', '/bot' + token + '/sendMessage', payload, {'Content-Type': 'application/json'})
        response = conn.getresponse()
        if response.status != 200 or not json.load(response).get('ok'):
            raise ValueError()
    except Exception:
        raise RuntimeError('Telegram delivery failed') from None
    finally:
        conn.close()


def render(urgent, review, success):
    title = '🔴 Homelab · Action needed' if urgent else (
        '🟠 Homelab · Review' if review else '🟢 Homelab · Maintenance')
    sections = [title]
    for header, items in [('Check now', urgent), ('Review', review), ('Completed', success)]:
        if items:
            sections.append(header + '\n' + '\n'.join('• ' + line for line in items))
    return '\n\n'.join(sections)


def parse_service_exposure(text: str) -> dict[str, bool]:
    """Return {compose_service: True_if_unexposed} from the ---PORTS section.

    A service is considered unexposed only when it is positively observed in
    docker ps, every matching container has no published host port ('->') and
    is not attached to the 'host' network.
    """
    unexposed: dict[str, bool] = {}
    for line in text.splitlines():
        line = line.strip()
        if not line or '|' not in line:
            continue
        parts = line.split('|', 2)
        if len(parts) != 3:
            continue
        service, networks, ports = (p.strip() for p in parts)
        if not service:
            continue
        net_names = {n.strip() for n in networks.split(',') if n.strip()}
        safe = ('host' not in net_names) and ('->' not in ports)
        unexposed[service] = unexposed.get(service, True) and safe
    return unexposed


def is_kev_waived(hit: dict, now: int, unexposed: dict[str, bool] | None = None,
                  waivers: tuple[dict, ...] = KEV_WAIVERS) -> bool:
    """Return True if a KEV hit matches an active, exposure-verified waiver."""
    for waiver in waivers:
        if (hit.get('service') != waiver['service']
                or hit.get('id') != waiver['id']
                or hit.get('library') != waiver['library']
                or hit.get('version') != waiver['version']):
            continue
        deadline = datetime.fromisoformat(waiver['expires'] + 'T23:59:59+00:00').timestamp()
        if now > deadline:
            continue
        if waiver.get('require_unexposed', True):
            if not unexposed or not unexposed.get(hit['service'], False):
                continue
        return True
    return False


def collect(state, now, daily):
    urgent, review, success = [], [], []
    seen, cache = {}, {}
    notices = Path('/var/lib/homelab-fleet/notices.json')
    if notices.exists() and now - notices.stat().st_mtime < 8 * 3600:
        for vm, matches in json.loads(notices.read_text())['matches'].items():
            for usn, item in matches.items():
                alert = urgent if item['exploited'] else review
                alert.append(f"VM {vm} · {usn} affects {item['package']}. Check Ubuntu updates.")
    else:
        urgent.append('Ubuntu advisory checks overdue. Check fleet-notices.')
    inventory = dict(guests())
    for vm in ('100', '101', '120', '130', '140', '150'):
        inventory.setdefault(vm, None)
    flagged = []
    combined = []
    total = 0
    for vm, name in [('host', 'Proxmox'), *inventory.items()]:
        if not name:
            urgent.append(f'VM {vm} is offline. Check Proxmox.')
            continue
        try:
            raw = read_host() if vm == 'host' else read_guest(vm)
            data, _, extra = raw.partition('---FLEET')
            packages, reboot, images = parse(data)
            if vm != 'host':
                fleet_raw, _, ports_raw = extra.partition('---PORTS')
                status = json.loads(fleet_raw)
                unexposed = parse_service_exposure(ports_raw)
                combined.append(status.get('last', {}).get('all', 0))
                if not status['healthy']:
                    urgent.append(f'{name} · Service or storage check failed. Check fleet health.')
                if status['packages'] and daily:
                    total += status['packages']
                if status.get('stale'):
                    urgent.append(f"{name} · Missed {status['stale']} run. Check timers.")
                for hit in status.get('exploited', []):
                    if is_kev_waived(hit, now, unexposed):
                        continue
                    service = {'immich-machine-learning': 'Immich ML'}.get(hit['service'], hit['service'])
                    urgent.append(f"{service} · {hit['library']} {hit['version']} matches CISA's exploited list "
                                  f"({hit['id']}). Check for a patched image before exposing this service.")
                if status.get('critical') or status.get('high'):
                    flagged.append(name)
                if status.get('apps'):
                    report = json.loads(data.partition('---AUTOUPDATE')[2])
                    age = now - datetime.fromisoformat(report['finished_at']).timestamp()
                    if age > 32 * 3600:
                        urgent.append(f'{name} · Image updater overdue. Check its journal.')
                    for failure in report['failed'][:3]:
                        service = re.sub('[^a-zA-Z0-9_-]', '', failure.split()[0])[:30]
                        if 'rolled back, healthy again' in failure or 'paused after rollback' in failure:
                            review.append(f'{name} · {service} rolled back. Review paused release.')
                        else:
                            urgent.append(f'{name} · {service} update failed. Check the image updater log.')
                    if daily and age < 25 * 3600:
                        for item in report['updated']:
                            label = {'webserver': 'Paperless', 'db': 'PostgreSQL', 'broker': 'Valkey',
                                     'redis': 'Valkey', 'database': 'Immich PostgreSQL',
                                     'immich-server': 'Immich', 'immich-machine-learning': 'Immich ML',
                                     'seerr': 'Seerr', 'qbittorrent': 'qBittorrent',
                                     'uptime-kuma': 'Uptime Kuma'}.get(item.split()[0], item.split()[0])
                            version = item.rsplit(' -> ', 1)[-1].split()[0].split('_')[0]
                            if label == 'Immich ML':
                                continue
                            if label in ('PostgreSQL', 'Valkey', 'Seerr', 'Uptime Kuma', 'qBittorrent'):
                                label = f'{label} ({name})' if label == 'Valkey' else label
                                success.append(f'{label} image refreshed')
                            else:
                                success.append(f'{label} updated to {version}')
                    if any('review major' in item for item in report.get('waiting', [])):
                        review.append(f'{name} · Check a new major or unrecognised image version.')
            if reboot and now - reboot > 86400:
                urgent.append(f'{name} · Reboot overdue. Check backup and maintenance logs.')
            overdue = []
            security_overdue = []
            for pkg in filter(critical, packages):
                key = vm + '|' + pkg['name']
                seen[key] = state.get('first_seen', {}).get(key, now)
                age = now - seen[key]
                if '-security' in pkg['suite'] and age >= SECURITY_OVERDUE_HOURS * 3600:
                    security_overdue.append(pkg['name'])
                elif age > 2 * 86400:
                    overdue.append(pkg)
            if security_overdue:
                names = sorted(set(security_overdue))
                sample = ', '.join(names[:4]) + (', …' if len(names) > 4 else '')
                noun = 'patch' if len(names) == 1 else 'patches'
                urgent.append(f"{name} · {len(names)} security {noun} overdue ({sample}). Check apt.")
            if overdue:
                review.append(f"{name} · Pending over 48h\n  " + ', '.join(summarise(overdue)[:4]))
            if daily:
                for app in app_updates(images, cache):
                    if 'new major version' in app:
                        review.append(f'{name} · {app}')
        except Exception:
            urgent.append(f'{name} · Monitoring failed. Check guest agent and reports.')
    if daily and (total or success) and not any('offline' in s or 'failed' in s for s in urgent):
        success.append(f'{len(inventory)} VMs passed health checks')
    if total:
        success.insert(0, f'{total} package installations across the fleet')
    if flagged:
        review.append(f'{len(flagged)} servers have additional image advisories. '
                      'Compatible updates run nightly.')
    failed_units = set()
    for unit in ('proxmox-auto-update', 'fleet-notices', 'fleet@security', 'fleet@images', 'fleet@docker',
                 'fleet@os', 'fleet@health', 'fleet@scan'):
        if subprocess.call(['systemctl', 'is-failed', '--quiet', unit]) == 0:
            failed_units.add(unit)
            urgent.append(f'{unit} failed. Inspect the system journal.')
    combined_at = min(combined) if len(combined) == 6 else 0
    for job, hours in [('security', 8), ('os', 30), ('images', 30), ('docker', 30),
                       ('health', 30), ('scan', 30)]:
        if f'fleet@{job}' in failed_units:
            continue
        stamp = Path('/var/lib/homelab-fleet') / job
        last = stamp.stat().st_mtime if stamp.exists() else 0
        if job in ('os', 'docker'):
            last = max(last, combined_at)
        if now - last > hours * 3600:
            urgent.append(f'{job} job overdue. Check fleet@{job}.')
    for timer in ('proxmox-auto-update.timer', 'update-watch.timer', 'fleet-alert.timer'):
        if subprocess.call(['systemctl', 'is-active', '--quiet', timer]) != 0:
            urgent.append(f'{timer} stopped. Check scheduling.')
    return urgent, review, success, seen


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--dry-run', action='store_true')
    parser.add_argument('--urgent', action='store_true')
    args = parser.parse_args()
    if args.urgent and fleet_running():
        return
    now = int(time.time())
    state = json.loads(STATE.read_text()) if STATE.exists() else {}
    urgent, review, success, seen = collect(state, now, not args.urgent)
    completed = sorted(success)
    weekly = now - state.get('weekly', 0) >= 7 * 86400
    previous_urgent = set(state.get('urgent', []))
    current_urgent = set(urgent)
    new_urgent = current_urgent - previous_urgent
    cleared = not current_urgent and bool(previous_urgent)
    if args.urgent:
        review, success = [], []
    elif sorted(success) == state.get('completed') and not weekly:
        success = []
        review = [line for line in review if line not in state.get('review', [])]
    elif weekly:
        success.append('Weekly maintenance check completed')
    else:
        review = [line for line in review if line not in state.get('review', [])]
    if cleared:
        success.append('Previous urgent alerts cleared')
    due = (urgent and (bool(new_urgent) or now - state.get('alarm', 0) >= 86400)) or review or success
    message = render(urgent, review, success)
    if args.dry_run:
        print(message if due else 'No notification due')
        return
    if due:
        send(message)
        if urgent:
            state['alarm'] = now
    if not args.urgent:
        state['completed'] = completed
        if weekly:
            state['weekly'] = now
            state['review'] = review
        else:
            state['review'] = list(set(state.get('review', []) + review))
    state.update(first_seen=seen, urgent=sorted(urgent))
    STATE.parent.mkdir(parents=True, exist_ok=True)
    tmp = STATE.with_suffix('.tmp')
    tmp.write_text(json.dumps(state))
    tmp.replace(STATE)


if __name__ == '__main__':
    main()
