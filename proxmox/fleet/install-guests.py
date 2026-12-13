#!/usr/bin/python3
"""Run from a root-only staging directory containing the flat deployment bundle."""
import json
from pathlib import Path
import subprocess as sp
import sys

apps = {'150': 'media', '140': 'n8n', '130': 'home-services', '120': 'immich'}


def execute(vm, command, filename=None):
    data = Path(filename).read_bytes() if filename else b''
    res = json.loads(sp.check_output(['qm', 'guest', 'exec', vm, '--pass-stdin', '1', '--',
                                      'sh', '-ec', command], input=data))
    if res.get('exitcode') != 0:
        raise RuntimeError((vm, filename, res.get('err-data', '')[:200]))


def install(vm, filename, path, mode='700'):
    execute(vm, f'''umask 077
        test ! -f {path} || cp -an {path} {path}.before-fleet
        cat > {path}.fleet-new
        chmod {mode} {path}.fleet-new
        mv {path}.fleet-new {path}''', filename)


for vm in sys.argv[1:] or [*apps, '100', '101']:
    print(vm, flush=True)
    install(vm, 'guest.py', '/usr/local/sbin/homelab-fleet')
    execute(vm, 'test -f /var/lib/homelab-fleet/expected || /usr/local/sbin/homelab-fleet baseline')
    if vm in apps:
        install(vm, 'scan.py', '/usr/local/sbin/homelab-scan')
        install(vm, 'auto-update-images.py', '/usr/local/sbin/homelab-auto-update')
        install(vm, apps[vm] + '.json', '/etc/homelab-auto-update.json', '600')
        execute(vm, 'mkdir -p /etc/systemd/system/homelab-auto-update.service.d')
        install(vm, 'lock.conf', '/etc/systemd/system/homelab-auto-update.service.d/lock.conf', '644')
        execute(vm, 'systemctl daemon-reload')
