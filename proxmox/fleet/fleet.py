#!/usr/bin/python3
"""Serialize guest maintenance with host backups and verify every transition."""
import datetime as dt
import fcntl
import json
from pathlib import Path
import socket
import subprocess as sp
import sys
import time
from zoneinfo import ZoneInfo

IDS = ('150', '140', '130', '120', '100', '101')
GUEST = '/usr/local/sbin/homelab-fleet'
ROOT = Path('/var/lib/homelab-fleet')


def output(*cmd):
    return sp.check_output(cmd, text=True, timeout=120).strip()


def api(path, *args):
    return json.loads(output('pvesh', 'get', path, *args, '--output-format', 'json'))


def backups():
    jobs = [j for j in api('/cluster/backup') if j.get('enabled') and
            set(IDS).issubset(str(j.get('vmid', '')).split(','))]
    job, = jobs
    store = job['storage']
    conf = api('/storage/' + store)
    if conf['type'] != 'nfs' or output('findmnt', '-n', '-M', conf['path'], '-o', 'SOURCE') != (
            conf['server'] + ':' + conf['export']):
        raise RuntimeError('backup mount identity mismatch')
    files = api('/nodes/' + socket.gethostname().split('.')[0] + '/storage/' + store + '/content',
                '--content', 'backup')
    return {str(f['vmid']) for f in files if f.get('size', 0) > 0 and
            0 <= time.time() - f['ctime'] < 96 * 3600}


def guest(vm, *cmd):
    d = json.loads(output('qm', 'guest', 'exec', vm, '--timeout', '85', '--', *cmd))
    if d.get('exitcode') != 0 or not d.get('exited'):
        raise RuntimeError(f'VM {vm} {cmd[0]} failed')
    return d.get('out-data', '').strip()


def verify(vm, old=None):
    for attempt in range(60):
        try:
            status = json.loads(guest(vm, GUEST, 'check'))
            if status['boot'] != old and (not old or not status['reboot']):
                return status
        except Exception:
            if attempt == 59:
                raise
        time.sleep(8)
    raise RuntimeError(f'VM {vm} did not recover')


def check_scan_memory():
    # Leave the HA trial floor plus one Trivy container's memory limit.
    if not Path('/run/ha-trial-160.json').exists():
        return
    if output('qm', 'status', '160') != 'status: running':
        return
    available = next(int(line.split()[1]) for line in Path('/proc/meminfo').read_text().splitlines()
                     if line.startswith('MemAvailable:'))
    if available < 3 * 1024**2:
        print(f'scan deferred during HA trial: {available} KiB available', flush=True)
        raise RuntimeError('scan deferred')


def update(vm, mode):
    print(vm, mode, flush=True)
    if mode == 'health':
        print(verify(vm), flush=True)
        return
    if mode != 'security':
        verify(vm)
    # Run independently of guest-agent restarts. Match this invocation, never a stale success.
    token = str(time.time_ns())
    cmd = ['flock', '-n', '/run/homelab-fleet.lock', GUEST, mode]
    if mode == 'activate':
        cmd = ['true']
    if mode == 'scan':
        check_scan_memory()
        cmd = ['flock', '-n', '/run/homelab-fleet.lock', '/usr/local/sbin/homelab-scan']
    if mode == 'images':
        cmd = ['systemctl', 'start', 'homelab-auto-update.service']
    guest(vm, 'systemd-run', '--unit=fleet-' + token, '--collect', 'sh', '-c',
          '"$@" && echo ' + token + ' >/run/fleet-ok || { echo ' + token +
          ' >/run/fleet-error; exit 1; }', 'fleet', *cmd)
    for _ in range(450):
        time.sleep(6)
        try:
            result = guest(vm, 'sh', '-c', 'cat /run/fleet-ok /run/fleet-error 2>/dev/null; true')
        except Exception:
            continue
        if token in result.splitlines():
            if guest(vm, 'sh', '-c', 'cat /run/fleet-ok 2>/dev/null || true') != token:
                raise RuntimeError(f'VM {vm} failed, see fleet-{token}')
            break
    else:
        raise RuntimeError(f'VM {vm} timed out')
    status = verify(vm)
    print(vm, status, flush=True)
    stale = mode in ('docker', 'all', 'activate') and 'NEEDRESTART-SVC: dbus.service' in guest(
        vm, 'needrestart', '-b')
    if mode in ('docker', 'all', 'activate') and (status['reboot'] or stale):
        if mode == 'docker' and dt.datetime.now(ZoneInfo('Australia/Sydney')).hour not in (5, 6):
            raise RuntimeError('outside guest reboot window')
        guard = ROOT / ('reboot-' + vm)
        if guard.exists() and time.time() - guard.stat().st_mtime < 20 * 3600:
            raise RuntimeError('repeated reboot request')
        guest(vm, 'sh', '-ec', 'command -v fuser >/dev/null; if fuser -s /var/lib/dpkg/lock /var/lib/dpkg/lock-frontend; '
              'then exit 1; fi; flock -n /run/homelab-fleet.lock systemd-run --on-active=4s systemctl reboot')
        guard.touch()
        time.sleep(16)
        verify(vm, status['boot'])
        print(vm, 'reboot verified', flush=True)


def main(mode, ids):
    if mode not in ('activate', 'all', 'os', 'security', 'docker', 'images', 'health', 'scan'):
        raise ValueError(mode)
    ROOT.mkdir(mode=0o700, parents=True, exist_ok=True)
    with open('/run/vzdump.lock', 'a') as lock:
        if mode not in ('health', 'scan'):
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        ready = backups() if mode not in ('health', 'security', 'scan') else set(IDS)
        failures = []
        for vm in ids:
            if vm not in IDS or vm not in ready:
                raise RuntimeError('missing recent backup for VM ' + vm)
            if (mode in ('images', 'scan') and vm in ('100', '101')) or (mode == 'os' and vm == '101'):
                continue
            try:
                update(vm, mode)
            except Exception as exc:
                if mode not in ('security', 'health', 'scan'):
                    raise
                failures.append(vm)
                print(vm, type(exc).__name__, flush=True)
        if failures:
            raise RuntimeError(f'{mode} failed for {failures}')
        if ids == IDS:
            (ROOT / mode).touch()


if __name__ == '__main__':
    main(sys.argv[1], tuple(sys.argv[2:]) or IDS)
