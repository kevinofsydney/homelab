#!/usr/bin/python3
"""Correlate recent Ubuntu notices against installed guest packages. No inventory leaves the host."""
import json
from pathlib import Path
import re
import subprocess
import time
import urllib.request

ROOT = Path('/var/lib/homelab-fleet')
USN = 'https://ubuntu.com/security/notices.json?limit=10'
KEV = 'https://www.cisa.gov/sites/default/files/feeds/known_exploited_vulnerabilities.json'


def fetch(url):
    with urllib.request.urlopen(url, timeout=90) as reply:
        return json.load(reply)


def matches(notices, kev, suite, packages):
    results = {}
    for notice in notices:
        for p in notice['release_packages'].get(suite, []):
            if p.get('is_source') or p['name'] not in packages:
                continue
            version = packages[p['name']]
            if not all(re.fullmatch(r'[0-9][a-zA-Z0-9+.~:-]*', v) for v in (version, p['version'])):
                continue
            if subprocess.call(['dpkg', '--compare-versions', version, 'lt', p['version']]) == 0:
                results[notice['id']] = dict(package=p['name'], fixed=p['version'],
                                              exploited=sorted(kev.intersection(notice['cves_ids'])))
    return results


def main():
    notices = fetch(USN)['notices']
    kev = {v['cveID'] for v in fetch(KEV)['vulnerabilities']}
    if not notices or not kev:
        raise ValueError('empty advisory feed')
    results = {}
    for vm in ('100', '101', '120', '130', '140', '150'):
        data = json.loads(subprocess.check_output([
            'qm', 'guest', 'exec', vm, '--', 'sh', '-ec',
            """. /etc/os-release; echo "$VERSION_CODENAME"
dpkg-query -W -f='${Package} ${Version}\\n'"""], timeout=60))
        if data.get('exitcode') != 0 or data.get('out-truncated'):
            raise RuntimeError('incomplete package data')
        suite, *lines = data['out-data'].splitlines()
        packages = dict(line.split() for line in lines if len(line.split()) == 2)
        results[vm] = matches(notices, kev, suite, packages)
    dest = ROOT / 'notices.json'
    tmp = dest.with_suffix('.tmp')
    tmp.write_text(json.dumps({'time': time.time(), 'matches': results}))
    tmp.replace(dest)


if __name__ == '__main__':
    main()
