#!/usr/bin/python3
"""Install from the root-only staging directory after running each job manually."""
import json
from pathlib import Path
import subprocess as sp

UNITS = Path('/etc/systemd/system')
times = {'os': '01:00', 'images': '04:30', 'docker': '05:30', 'security': '00,06,12,18:35',
         'scan': '08:00', 'health': '07:30'}
timers = []


def run(*cmd):
    sp.run(cmd, check=True)


def timer(name, clock):
    unit = name + '.timer'
    (UNITS / unit).write_text(f"""[Unit]
Description=Homelab {name} schedule

[Timer]
OnCalendar=*-*-* {clock}:00 Australia/Sydney
Persistent=false

[Install]
WantedBy=timers.target
""")
    timers.append(unit)


run('cp', '-an', '/usr/local/sbin/update-watch', '/usr/local/sbin/update-watch.before-fleet')
run('install', '-m', '700', 'update-watch.py', '/usr/local/sbin/update-watch')
run('install', '-m', '700', 'advisories.py', '/usr/local/sbin/homelab-notices')
(UNITS / 'fleet-notices.service').write_text('''[Unit]
Description=Check Ubuntu Security Notices against installed packages
OnFailure=fleet-alert.service

[Service]
Type=oneshot
ExecStart=/usr/local/sbin/homelab-notices
TimeoutStartSec=10min
''')
timer('fleet-notices', '01,07,13,19:20')
run('install', '-m', '700', 'fleet.py', '/usr/local/sbin/homelab-fleet')
(UNITS / 'fleet@.service').write_text("""[Unit]
Description=Homelab guest maintenance %i
After=pve-cluster.service network-online.target
OnFailure=fleet-alert.service

[Service]
Type=oneshot
ExecStart=/usr/local/sbin/homelab-fleet %i
TimeoutStartSec=infinity
""")
(UNITS / 'fleet-alert.service').write_text("""[Unit]
Description=Check maintenance exceptions
After=pve-cluster.service network-online.target

[Service]
Type=oneshot
ExecStart=/usr/bin/flock -w 120 /run/update-watch.lock /usr/local/sbin/update-watch --urgent
TimeoutStartSec=15min
""")
drop = UNITS / 'update-watch.service.d'
drop.mkdir(exist_ok=True)
(drop / 'fleet.conf').write_text("""[Service]
ExecStart=
ExecStart=/usr/bin/flock -w 120 /run/update-watch.lock /usr/local/sbin/update-watch
""")
for job, clock in times.items():
    timer('fleet@' + job, clock)
timer('fleet-alert', '*:07,22,37,52')
run('systemctl', 'daemon-reload')
run('systemd-analyze', 'verify', *timers)
run('systemctl', 'enable', '--now', *timers)

# Only retire the independent timers after the replacement schedule is active.
run('systemctl', 'is-active', '--quiet', 'fleet@images.timer')
for vm in ('150', '140', '130', '120'):
    result = json.loads(sp.check_output(['qm', 'guest', 'exec', vm, '--', 'systemctl',
                                         'disable', '--now', 'homelab-auto-update.timer']))
    if result.get('exitcode') != 0:
        raise RuntimeError(f'VM {vm}: verify duplicate timer')
