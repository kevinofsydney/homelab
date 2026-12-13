#!/usr/bin/python3
"""Match local running image archives with Trivy advisories and CISA KEV."""
import json
import os
from pathlib import Path
import shutil
import subprocess as sp
import tempfile
import time
import urllib.request

IMAGE = 'aquasec/trivy@sha256:6c905f47039ccead7e05e9c452b9a880e02d5a410d7eb6b70fa71fd9f7f54a36'
ROOT = Path('/var/lib/homelab-fleet')
FEED = 'https://www.cisa.gov/sites/default/files/feeds/known_exploited_vulnerabilities.json'


def severity(v, kev):
    if v['VulnerabilityID'] in kev:
        return 'exploited'
    if v['Severity'] in ('HIGH', 'CRITICAL') and v.get('FixedVersion'):
        return v['Severity'].lower()
    return None


def scan():
    os.umask(0o077)
    with urllib.request.urlopen(FEED, timeout=60) as resp:
        kev = {item['cveID'] for item in json.load(resp)['vulnerabilities']}
    if not kev:
        raise RuntimeError('empty KEV catalogue')
    cache = ROOT / 'trivy'
    cache.mkdir(exist_ok=True)
    docker = ['docker', 'run', '--rm', '--cap-drop=ALL', '--security-opt=no-new-privileges',
              '--memory=1500m', '--cpus=1', '-v', f'{cache}:/root/.cache/trivy']
    sp.run([*docker, IMAGE, 'image', '--download-db-only'], check=True, timeout=900)
    found = {}
    inventory = {}
    raw = sp.check_output(['docker', 'ps', '-q'], text=True).split()
    fmt = '{{.Name}} {{.Image}} {{index .Config.Labels "com.docker.compose.service"}}'
    for line in sp.check_output(['docker', 'inspect', '-f', fmt, *raw], text=True).splitlines():
        name, image, service = line.split(' ', 2)
        inventory.setdefault(image, []).append(service or name)
    if not inventory:
        raise RuntimeError('no images found')
    for image, services in inventory.items():
        with tempfile.TemporaryDirectory(dir=ROOT) as tmp:
            archive = Path(tmp) / 'image.tar'
            size = int(sp.check_output(['docker', 'image', 'inspect', '-f', '{{.Size}}', image]))
            if shutil.disk_usage(ROOT).free < 3 * 1024**3 + 2 * size:
                raise RuntimeError('insufficient scan space')
            sp.run(['docker', 'save', '-o', archive, image], check=True, timeout=900)
            cmd = [*docker, '--network=none', '-v',
                f'{archive}:/image.tar:ro', IMAGE, 'image', '--skip-db-update', '--skip-java-db-update',
                '--offline-scan', '--scanners', 'vuln', '--timeout', '12m', '--format', 'json',
                '--input', '/image.tar']
            proc = sp.run(cmd, capture_output=True, timeout=800)
            if b'Java DB' in proc.stderr and proc.returncode:
                sp.run([*docker, IMAGE, 'image', '--download-java-db-only'], check=True, timeout=1200)
                proc = sp.run(cmd, capture_output=True, timeout=800)
            if proc.returncode:
                print(proc.stderr.decode(errors='replace')[-600:])
                proc.check_returncode()
            result = json.loads(proc.stdout)
            for item in result.get('Results', []):
                for v in item.get('Vulnerabilities', []):
                    level = severity(v, kev)
                    if level:
                        for service in services:
                            found.setdefault(service, {})[v['VulnerabilityID']] = [
                                level, v['PkgName'], v['InstalledVersion'], v.get('FixedVersion', '')]
    payload = dict(time=int(time.time()), images=len(inventory), findings=found)
    temp = ROOT / 'scan.tmp'
    temp.write_text(json.dumps(payload))
    temp.replace(ROOT / 'scan.json')
    print('Scanned', len(inventory), 'images')


if __name__ == '__main__':
    scan()
