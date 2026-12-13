#!/usr/bin/python3
"""Exercise a real PostgreSQL restore without publishing a port or mounting live data."""
import runpy
import subprocess as sp
import tempfile
import time
from pathlib import Path

updater = runpy.run_path('/usr/local/sbin/homelab-auto-update')


def docker(*args):
    return sp.check_output(['docker', *args], text=True).strip()


source, = docker('ps', '-q', '--filter', 'name=database', '--filter', 'name=paperless-db').split()
image = docker('inspect', '-f', '{{.Image}}', source)
sql = 'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -Atc "select count(*) from pg_tables"'
expected = docker('exec', source, 'sh', '-ec', sql)
with tempfile.TemporaryDirectory(prefix='restore-check-', dir='/var/tmp') as tmp:
    root = Path(tmp)
    data = root / 'pg'
    data.mkdir(mode=0o700)
    with sp.Popen(['docker', 'exec', source, 'sh', '-ec',
                   'pg_basebackup -U "$POSTGRES_USER" -X fetch -Ft -D -'],
                  stdout=sp.PIPE) as backup:
        sp.run(['tar', '-xf', '-', '-C', data], stdin=backup.stdout, check=True)
        if backup.wait():
            raise RuntimeError('backup failed')
    sp.run(['chown', '--reference', data / 'PG_VERSION', data], check=True)
    updater['snapshot_dir'](data, root / 'copy')
    (data / 'PG_VERSION').write_text('invalid')
    updater['restore_dir'](root / 'copy')
    test = docker('run', '-d', '--network=none', '--memory=1g',
                  '-v', f'{data}:/var/lib/postgresql/data', image)
    try:
        user = docker('exec', source, 'sh', '-ec', 'echo "$POSTGRES_USER"')
        db = docker('exec', source, 'sh', '-ec', 'echo "$POSTGRES_DB"')
        for _ in range(90):
            if not sp.call(['docker', 'exec', test, 'pg_isready', '-U', user, '-d', db]):
                break
            time.sleep(1)
        actual = docker('exec', '-e', 'POSTGRES_USER=' + user, '-e', 'POSTGRES_DB=' + db,
                        test, 'sh', '-ec', sql)
        if actual != expected:
            raise RuntimeError('table count mismatch')
        print('Restored isolated database, matching table count:', actual)
    finally:
        docker('rm', '-fv', test)
