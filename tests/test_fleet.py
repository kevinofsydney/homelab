import importlib.util
import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]


def load(path):
    spec = importlib.util.spec_from_file_location('component', ROOT / path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


watch = load('proxmox/update-watch/update-watch.py')
images = load('scripts/auto-update-images.py')
fleet = load('proxmox/fleet/fleet.py')
scanner = load('proxmox/fleet/scan.py')
guest = load('proxmox/fleet/guest.py')


class Maintenance(unittest.TestCase):
    @patch.object(fleet, 'output', return_value='status: running')
    def test_trial_scan_headroom(self, status):
        with patch.object(Path, 'exists', return_value=True), patch.object(Path, 'read_text') as read:
            read.return_value = 'MemAvailable: 3145727 kB'
            with self.assertRaisesRegex(RuntimeError, 'scan deferred'):
                fleet.check_scan_memory()
            status.return_value = 'status: stopped'
            fleet.check_scan_memory()
            status.return_value = 'status: running'
            read.return_value = 'MemAvailable: 3145728 kB'
            fleet.check_scan_memory()
        with patch.object(Path, 'exists', return_value=False):
            fleet.check_scan_memory()

    def test_docker_plugins_not_mislabeled(self):
        pkgs = [dict(name=n, version='2.0', **{'from': '1.0'})
                for n in ['docker-compose-plugin', 'docker-buildx-plugin']]
        self.assertIn('docker-compose-plugin 1.0→2.0', watch.summarise(pkgs))
        pkgs.append(dict(name='docker-ce', version='29.2', **{'from': '29.1'}))
        self.assertEqual(watch.summarise(pkgs), ['Docker 29.1→29.2'])

    def test_explicit_docker_major_gate(self):
        self.assertTrue(guest.compatible('5:29.9.1', '5:29.10.1'))
        self.assertFalse(guest.compatible('5:29.9.1', '5:30.0.1'))

    def test_exception_precedes_digest(self):
        report = watch.render(['offline'], ['upgrade'], ['installed'])
        self.assertIn('\n\nCheck now\n• offline', report)
        self.assertLess(report.index('offline'), report.index('installed'))

    def test_delivery_failure_does_not_silence_next_attempt(self):
        with tempfile.TemporaryDirectory() as root, patch.object(watch, 'STATE', Path(root) / 'state'), \
                patch.object(watch, 'collect', return_value=(['offline'], [], [], {})), \
                patch.object(watch.sys, 'argv', ['update-watch']), \
                patch.object(watch, 'send', side_effect=RuntimeError):
            with self.assertRaises(RuntimeError):
                watch.main()
            self.assertFalse(watch.STATE.exists())

    def test_kev_even_without_fix(self):
        item = dict(VulnerabilityID='CVE-test', Severity='LOW')
        self.assertEqual(scanner.severity(item, {'CVE-test'}), 'exploited')
        self.assertIsNone(scanner.severity(item, set()))

    def test_immich_uses_published_versions_only(self):
        rows = [dict(draft=False, prerelease=False, tag_name='v3.4.2'),
                dict(draft=False, prerelease=True, tag_name='v4.0.0')]
        with patch.object(images, 'http_get', return_value=(200, {}, json.dumps(rows))):
            self.assertEqual(images.list_tags('ghcr.io/immich-app/immich-server'), ['v3.4.2'])

    @unittest.skipUnless(importlib.util.find_spec('fcntl'), 'POSIX flock required')
    def test_rollout_stops_at_first_failure_and_missing_backup(self):
        host = load('proxmox/fleet/fleet.py')
        with tempfile.TemporaryDirectory() as root, patch.object(host, 'ROOT', Path(root)), \
                patch.object(host, 'open', return_value=tempfile.TemporaryFile()), \
                patch.object(host, 'backups', return_value={'150', '140'}), \
                patch.object(host, 'update', side_effect=RuntimeError) as update:
            with self.assertRaises(RuntimeError):
                host.main('docker', host.IDS)
            update.assert_called_once_with('150', 'docker')
        with tempfile.TemporaryDirectory() as root, patch.object(host, 'ROOT', Path(root)), \
                patch.object(host, 'open', return_value=tempfile.TemporaryFile()), \
                patch.object(host, 'backups', return_value=set()), patch.object(host, 'update') as update:
            with self.assertRaises(RuntimeError):
                host.main('docker', host.IDS)
            update.assert_not_called()

    def test_guest_run_with_retry_recovers_and_refreshes(self):
        calls, sleeps, refreshes = [], [], []

        def fake_run(cmd, check=False):
            calls.append(cmd)
            if len(calls) == 1:
                raise subprocess.CalledProcessError(1, cmd)
            return subprocess.CompletedProcess(cmd, 0)

        with patch.object(guest.sp, 'run', fake_run), \
             patch.object(guest, 'output', return_value=''), \
             patch.object(guest.time, 'sleep', sleeps.append):
            guest.run_with_retry(['unattended-upgrade'], before_retry=lambda: refreshes.append('refresh'))
        self.assertEqual(len(calls), 2)
        self.assertEqual(sleeps, [guest.APT_RETRY_DELAY])
        self.assertEqual(refreshes, ['refresh'])

    def test_guest_run_with_retry_aborts_when_dpkg_dirty(self):
        with patch.object(guest.sp, 'run', side_effect=subprocess.CalledProcessError(1, ['unattended-upgrade'])), \
             patch.object(guest, 'output', return_value='half-configured pkg'), \
             patch.object(guest.time, 'sleep') as sleep:
            with self.assertRaises(subprocess.CalledProcessError):
                guest.run_with_retry(['unattended-upgrade'])
        sleep.assert_not_called()
