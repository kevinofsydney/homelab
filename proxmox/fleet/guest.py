#!/usr/bin/python3
"""Guest-side maintenance. Run only through the host coordinator."""
import json
import os
from pathlib import Path
import re
import shutil
import socket
import subprocess as sp
import sys
import time

ROOT = Path('/var/lib/homelab-fleet')
CONFIG = Path('/etc/homelab-auto-update.json')
DOCKER = {'docker-ce', 'docker-ce-cli', 'docker-ce-rootless-extras',
          'docker-compose-plugin', 'docker-buildx-plugin', 'containerd.io'}
APT_RETRIES = 3
APT_RETRY_DELAY = 30


def output(*cmd):
    return sp.check_output(cmd, text=True, timeout=120).strip()


def run_with_retry(cmd, attempts=APT_RETRIES, delay=APT_RETRY_DELAY, before_retry=None):
    """Retry transient apt/mirror failures unless dpkg needs manual repair."""
    for attempt in range(attempts):
        try:
            return sp.run(cmd, check=True)
        except sp.CalledProcessError:
            if attempt == attempts - 1 or output('dpkg', '--audit'):
                raise
            time.sleep(delay)
            if before_retry:
                before_retry()


def apps():
    return json.loads(CONFIG.read_text())['apps'] if CONFIG.exists() else []


def containers():
    if not apps():
        return {}
    raw = output('docker', 'ps', '--format', '{{.Names}} {{.Status}}')
    return {line.split()[0]: line.split(' ', 1)[1] for line in raw.splitlines()}


def check():
    if output('dpkg', '--audit'):
        raise RuntimeError('unfinished dpkg transaction')
    # Ubuntu can listen through ssh.socket until the first connection.
    if sp.call(['systemctl', 'is-active', '--quiet', 'ssh']) != 0:
        with socket.create_connection(('127.0.0.1', 22), timeout=5) as ssh:
            if not ssh.recv(128).startswith(b'SSH-'):
                raise RuntimeError('no SSH greeting')
    for unit in ('ssh', 'tailscaled', 'qemu-guest-agent'):
        sp.run(['systemctl', 'is-active', '--quiet', unit], check=True)
    if json.loads(output('tailscale', 'status', '--json'))['BackendState'] != 'Running':
        raise RuntimeError('private access down')
    expected = json.loads((ROOT / 'expected').read_text())
    states = containers()
    for name in expected:
        status = states.get(name, '')
        if not status.startswith('Up ') or '(' in status and '(healthy)' not in status:
            raise RuntimeError('missing or unhealthy: ' + name)
    for app in apps():
        sp.run(app['deploy'][:-1], check=True, stdout=sp.DEVNULL, timeout=120)
        if app['name'] == 'n8n':
            sp.run(['curl', '-fsS', '--max-time', '10', 'http://127.0.0.1:5678/healthz'],
                   check=True, stdout=sp.DEVNULL)
    return {'boot': Path('/proc/sys/kernel/random/boot_id').read_text().strip(),
            'reboot': Path('/run/reboot-required').exists(), 'containers': len(expected)}


def compatible(old, new):
    def major(version):
        return int(version.split(':')[-1].split('.')[0])
    return major(old) == major(new)


def plan(mode):
    import apt
    cache = apt.Cache()
    simulation = output('apt-get', '-s', '--with-new-pkgs', 'upgrade')
    names = re.findall(r'^Inst (\S+)', simulation, re.M)
    selected = []
    for name in names:
        p = cache[name]
        if not p.is_installed:
            continue
        origins = {o.origin for o in p.candidate.origins if o.trusted}
        if name in DOCKER and mode in ('docker', 'all') and 'Docker' in origins:
            if not compatible(p.installed.version, p.candidate.version):
                raise RuntimeError('review Docker major upgrade: ' + name)
        elif mode in ('os', 'all') and (origins & {'Ubuntu', 'UbuntuESM', 'UbuntuESMApps'}
                                        or name == 'tailscale' and 'Tailscale' in origins):
            pass
        else:
            continue
        selected.append(name + '=' + p.candidate.version)
    if selected:
        cmd = ['apt-get', '-y', '--no-remove', '-o', 'Dpkg::Options::=--force-confdef',
               '-o', 'Dpkg::Options::=--force-confold', 'install', *selected]
        for name in re.findall(r'^Inst (\S+)', output(*cmd, '-s'), re.M):
            if name not in names or (mode == 'os' and name in DOCKER):
                raise RuntimeError('unexpected dependency: ' + name)
        return cmd, selected
    return [], []


def maintain(mode):
    os.environ.update(DEBIAN_FRONTEND='noninteractive', NEEDRESTART_MODE='l', LC_ALL='C')
    if shutil.disk_usage('/').free < 3 * 1024**3:
        raise RuntimeError('low disk space')
    if mode != 'security':
        check()
    run_with_retry(['apt-get', 'update', '--error-on=any'])
    before = output('dpkg-query', '-W').splitlines()
    try:
        if mode == 'security':
            run_with_retry(
                ['unattended-upgrade'],
                before_retry=lambda: run_with_retry(
                    ['apt-get', 'update', '--error-on=any'], attempts=2, delay=15
                ),
            )
        else:
            cmd, selected = plan(mode)
            if cmd:
                sp.run(cmd, check=True)
    finally:
        if apps():
            sp.run(['systemctl', 'start', 'docker'], check=True)
            # The NAS-backed stacks have restart=no. Re-run their storage gates.
            if set(json.loads((ROOT / 'expected').read_text())) - containers().keys():
                for app in apps():
                    sp.run(app['deploy'], check=True, timeout=900)
    for attempt in range(90):
        try:
            check()
            break
        except Exception:
            if attempt == 89:
                raise
            time.sleep(5)
    changed = sorted(set(output('dpkg-query', '-W').splitlines()) - set(before))
    with (ROOT / 'history').open('a') as f:
        print(json.dumps([int(time.time()), mode, len(changed)]), file=f)
    print('Updated', len(changed), 'packages')


def report():
    now = time.time()
    history = ROOT / 'history'
    result = dict(apps=bool(apps()), packages=0)
    if history.exists():
        result['packages'] = sum(count for t, _, count in
                                 map(json.loads, history.read_text().splitlines()) if now - t < 86400)
    try:
        check()
        result['healthy'] = True
    except Exception:
        result['healthy'] = False
    if apps():
        scan = ROOT / 'scan.json'
        if not scan.exists() or now - scan.stat().st_mtime > 32 * 3600:
            result['stale'] = 'image scan'
        if scan.exists():
            groups = json.loads(scan.read_text())['findings']
            for level in ('high', 'critical', 'exploited'):
                hits = sorted({cve for items in groups.values()
                               for cve, details in items.items() if details[0] == level})
                if level == 'exploited':
                    result[level] = [{'service': service, 'id': cve, 'library': details[1],
                                      'version': details[2], 'fix': details[3]}
                                     for service, items in groups.items() for cve, details in items.items()
                                     if details[0] == level][:3]
                else:
                    result[level] = len(hits)
    result['last'] = {}
    if history.exists():
        for timestamp, mode, count in map(json.loads, history.read_text().splitlines()):
            result['last'][mode] = timestamp
    return result


if __name__ == '__main__':
    ROOT.mkdir(mode=0o700, parents=True, exist_ok=True)
    mode = sys.argv[1]
    if mode == 'baseline':
        with (ROOT / 'expected').open('x') as f:
            json.dump(sorted(containers()), f)
    elif mode == 'report':
        print(json.dumps(report()))
    elif mode == 'check':
        print(json.dumps(check()))
    elif mode == 'plan':
        print(plan('all')[1])
    elif mode in ('os', 'docker', 'all', 'security'):
        maintain(mode)
    else:
        raise SystemExit('unknown mode')
