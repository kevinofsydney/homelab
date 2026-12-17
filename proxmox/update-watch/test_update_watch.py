import importlib.util
import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

spec = importlib.util.spec_from_file_location('update_watch', 'update-watch.py')
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)

GUEST = """tailscale/unknown 1.106.4 amd64 [upgradable from: 1.104.7]
docker-ce/noble 5:29.10.1-1~ubuntu.24.04~noble amd64 [upgradable from: 5:29.9.2-1~ubuntu.24.04~noble]
containerd.io/noble 2.4.2-4~ubuntu.24.04~noble amd64 [upgradable from: 2.4.2-3~ubuntu.24.04~noble]
dbus/noble-security 1.14.10-4ubuntu4.2 amd64 [upgradable from: 1.14.10-4ubuntu4.1]
vim/noble-updates 2:9.1.0016-1ubuntu7.9 amd64 [upgradable from: 2:9.1.0016-1ubuntu7.8]
---REBOOT
1000
---IMAGES
n8nio/n8n:3.6.0
ghcr.io/immich-app/immich-server:v3.3.5@sha256:abc
docker.io/linuxserver/radarr@sha256:def
"""


class UpdateWatchTests(unittest.TestCase):
    def test_alert_text_is_ascii_for_telegram(self):
        out = m.ascii_safe('Title\n\u2022 a 1.2\u21921.3, \u2026 \u00e9')
        self.assertEqual(out, 'Title\n- a 1.2->1.3, ... ?')
        out.encode('ascii')

    def test_parse_reads_packages_reboot_and_images(self):
        packages, reboot, images = m.parse(GUEST)
        self.assertEqual([p['name'] for p in packages], ['tailscale', 'docker-ce', 'containerd.io', 'dbus', 'vim'])
        self.assertEqual(packages[0]['from'], '1.104.7')
        self.assertEqual(reboot, 1000)
        self.assertEqual(len(images), 3)

    def test_only_security_and_watchlist_packages_are_critical(self):
        packages, _, _ = m.parse(GUEST)
        self.assertEqual([p['name'] for p in packages if m.critical(p)], ['tailscale', 'docker-ce', 'containerd.io', 'dbus'])

    def test_summary_folds_docker_and_shows_real_changes(self):
        packages, _, _ = m.parse(GUEST)
        watch = [p for p in packages if m.WATCHLIST.match(p['name'])]
        self.assertEqual(m.summarise(watch), ['Docker 29.9.2→29.10.1', 'tailscale 1.104.7→1.106.4'])
        self.assertEqual(m.change('2.4.2-3~ubuntu', '2.4.2-4~ubuntu'), '2.4.2-3→2.4.2-4')

    def test_release_line_rules(self):
        found = [((3, 6, 0), True), ((3, 5, 5), False), ((1, 123, 105), False)]
        self.assertEqual(m.newest_for((3, 5, 4), found), (3, 5, 5))
        self.assertEqual(m.newest_for((3, 6, 0), found), (3, 6, 0))
        self.assertEqual(m.newest_for((3, 6, 0), found + [((3, 6, 1), True), ((3, 7, 0), True)]), (3, 6, 1))

    def test_app_updates_only_for_known_tagged_images(self):
        _, _, images = m.parse(GUEST)
        releases = {'n8n-io/n8n': [((3, 6, 1), True)], 'immich-app/immich': [((4, 0, 0), False)]}
        with patch.object(m, 'releases', lambda repo, cache: releases.get(repo, [])):
            self.assertEqual(m.app_updates(images, {}), ['immich-server 3.3.5 → 4.0.0 (new major version)', 'n8n 3.6.0 → 3.6.1'])

    def test_grace_period_and_repeat(self):
        now = 10 * 86400
        state = {'first_seen': {'140|tailscale|1.106.4': now - 3 * 86400}}
        with patch.object(m, 'guests', lambda: [('140', 'n8n')]), \
             patch.object(m, 'read_host', lambda: '---REBOOT\n---IMAGES\n'), \
             patch.object(m, 'read_guest', lambda vmid: GUEST), \
             patch.object(m, 'releases', lambda repo, cache: []):
            lines, seen = m.build_findings(state, now)
        self.assertEqual(len(lines), 1)
        self.assertIn('tailscale 1.104.7→1.106.4', lines[0])
        self.assertNotIn('Docker', lines[0])  # first seen just now: still in its grace period
        self.assertIn('reboot needed for 9 days', lines[0])
        self.assertEqual(seen['140|docker-ce|5:29.10.1-1~ubuntu.24.04~noble'], now)

    def test_unreadable_guest_is_reported(self):
        def fail(vmid):
            raise RuntimeError('guest agent not running')
        with patch.object(m, 'guests', lambda: [('150', 'media')]), \
             patch.object(m, 'read_host', lambda: '---REBOOT\n---IMAGES\n'), \
             patch.object(m, 'read_guest', fail):
            lines, _ = m.build_findings({}, 0)
        self.assertEqual(lines, ['• media (150): could not check (guest agent not running)'])


    def test_auto_update_report_is_summarised_and_not_read_as_images(self):
        report = {'finished_at': '2026-12-13T17:40:00+00:00',
                  'updated': ['radarr 6.0.1 -> 6.0.2'],
                  'failed': ['sonarr 4.0 -> 4.1: unhealthy; rolled back, healthy again']}
        text = GUEST + '---AUTOUPDATE\n' + json.dumps(report) + '\n'
        _, _, images = m.parse(text)
        self.assertEqual(len(images), 3)
        finished = 1797183600  # 2026-12-13T17:40:00Z
        parts = m.auto_update_parts(text, finished + 3600)
        self.assertEqual(parts, ['auto-updated radarr 6.0.1 -> 6.0.2',
                                 'auto-update FAILED: sonarr 4.0 -> 4.1: unhealthy; rolled back, healthy again'])
        # A day later only the failure remains; after a week neither does.
        self.assertEqual(len(m.auto_update_parts(text, finished + 2 * 86400)), 1)
        self.assertEqual(m.auto_update_parts(text, finished + 9 * 86400), [])
        self.assertEqual(m.auto_update_parts(GUEST + '---AUTOUPDATE\n', finished), [])
        self.assertEqual(m.auto_update_parts(GUEST, finished), [])

    def test_service_exposure_parsing_fails_closed(self):
        raw = (
            'immich-server|immich_default|127.0.0.1:2283->2283/tcp\n'
            'immich-machine-learning|immich_default|\n'
            'redis|immich_default|6379/tcp\n'
            'hostnet|host|\n'
            'mixed|net1|\n'
            'mixed|net1|127.0.0.1:8080->8080/tcp\n'
        )
        exposure = m.parse_service_exposure(raw)
        self.assertFalse(exposure['immich-server'])
        self.assertTrue(exposure['immich-machine-learning'])
        self.assertTrue(exposure['redis'])
        self.assertFalse(exposure['hostnet'])
        self.assertFalse(exposure['mixed'])

    def test_kev_waiver_scope_expiry_and_exposure(self):
        hit = {'service': 'immich-machine-learning', 'id': 'CVE-2026-48710',
               'library': 'starlette', 'version': '0.50.0', 'fix': '1.0.1'}
        before_expiry = 1797201600  # 2026-12-14T00:00:00Z
        after_expiry = 1800000000   # 2027-01-15T00:00:00Z
        unexposed = {'immich-machine-learning': True}
        exposed = {'immich-machine-learning': False}

        self.assertTrue(m.is_kev_waived(hit, before_expiry, unexposed))
        self.assertFalse(m.is_kev_waived(hit, after_expiry, unexposed))
        self.assertFalse(m.is_kev_waived(hit, before_expiry, exposed))
        self.assertFalse(m.is_kev_waived(hit, before_expiry, {}))
        self.assertFalse(m.is_kev_waived(hit, before_expiry, None))
        self.assertFalse(m.is_kev_waived({**hit, 'id': 'CVE-2026-99999'}, before_expiry, unexposed))
        self.assertFalse(m.is_kev_waived({**hit, 'library': 'uvicorn'}, before_expiry, unexposed))
        self.assertFalse(m.is_kev_waived({**hit, 'version': '0.51.0'}, before_expiry, unexposed))
        self.assertFalse(m.is_kev_waived({**hit, 'service': 'immich-server'}, before_expiry, {'immich-server': True}))

    def test_collect_waives_unexposed_kev_and_alerts_when_exposed(self):
        now = 1797201600  # 2026-12-14T00:00:00Z
        hit = {'service': 'immich-machine-learning', 'id': 'CVE-2026-48710',
               'library': 'starlette', 'version': '0.50.0', 'fix': '1.0.1'}
        fleet = json.dumps({'apps': False, 'packages': 0, 'healthy': True, 'exploited': [hit], 'last': {'all': now}})
        guest_unexposed = f'---REBOOT\n---IMAGES\n---AUTOUPDATE\n---FLEET\n{fleet}\n---PORTS\nimmich-machine-learning|immich_default|\n'
        guest_exposed = f'---REBOOT\n---IMAGES\n---AUTOUPDATE\n---FLEET\n{fleet}\n---PORTS\nimmich-machine-learning|immich_default|127.0.0.1:3003->3003/tcp\n'

        class FakeStat:
            st_mtime = now

        class FakePath:
            def __init__(self, path):
                self._path = str(path)
            def exists(self):
                return True
            def stat(self):
                return FakeStat()
            def read_text(self):
                return json.dumps({'matches': {}})
            def __truediv__(self, other):
                return FakePath(f'{self._path}/{other}')

        def run_collect(guest_output):
            with patch.object(m, 'guests', lambda: [('120', 'immich')]), \
                 patch.object(m, 'read_host', lambda: '---REBOOT\n---IMAGES\n'), \
                 patch.object(m, 'read_guest', lambda vmid: guest_output), \
                 patch.object(m, 'Path', FakePath), \
                 patch.object(m.subprocess, 'call', side_effect=lambda cmd: 0 if 'is-active' in cmd else 1):
                urgent, _, _, _ = m.collect({}, now, False)
            return [u for u in urgent if 'Immich ML' in u]

        self.assertEqual(run_collect(guest_unexposed), [])
        self.assertEqual(len(run_collect(guest_exposed)), 1)

    def test_fleet_running_detects_activating_oneshot(self):
        res = subprocess.CompletedProcess(['systemctl'], 0, 'inactive\nactivating\ninactive\ninactive\n', '')
        with patch.object(m.subprocess, 'run', return_value=res):
            self.assertTrue(m.fleet_running())
        res_idle = subprocess.CompletedProcess(['systemctl'], 0, 'inactive\ninactive\nfailed\ninactive\n', '')
        with patch.object(m.subprocess, 'run', return_value=res_idle):
            self.assertFalse(m.fleet_running())

    def test_security_patches_grouped_and_wait_13_hours(self):
        now = 1797472327
        pkgs = '\n'.join([
            f'pkg{i}/noble-security 1.1 amd64 [upgradable from: 1.0]' for i in range(6)
        ])
        fleet = json.dumps({'apps': False, 'packages': 0, 'healthy': True, 'last': {'all': now}})
        guest_out = f'{pkgs}\n---REBOOT\n---IMAGES\n---AUTOUPDATE\n---FLEET\n{fleet}\n---PORTS\n'

        class FakeStat:
            st_mtime = now

        class FakePath:
            def __init__(self, path):
                self._path = str(path)
            def exists(self):
                return True
            def stat(self):
                return FakeStat()
            def read_text(self):
                return json.dumps({'matches': {}})
            def __truediv__(self, other):
                return FakePath(f'{self._path}/{other}')

        def run_with_age(hours):
            state = {'first_seen': {f'150|pkg{i}': now - hours * 3600 for i in range(6)}}
            with patch.object(m, 'guests', lambda: [('150', 'media')]), \
                 patch.object(m, 'read_host', lambda: '---REBOOT\n---IMAGES\n'), \
                 patch.object(m, 'read_guest', lambda vmid: guest_out), \
                 patch.object(m, 'Path', FakePath), \
                 patch.object(m.subprocess, 'call', side_effect=lambda cmd: 0 if 'is-active' in cmd else 1):
                urgent, _, _, _ = m.collect(state, now, False)
            return [u for u in urgent if 'security patch' in u]

        self.assertEqual(run_with_age(6), [])
        grouped = run_with_age(13)
        self.assertEqual(grouped, ['media · 6 security patches overdue (pkg0, pkg1, pkg2, pkg3, …). Check apt.'])

    def test_failed_unit_suppresses_redundant_overdue_alert(self):
        now = 1797472327
        fleet = json.dumps({'apps': False, 'packages': 0, 'healthy': True, 'last': {'all': now}})
        guest_out = f'---REBOOT\n---IMAGES\n---AUTOUPDATE\n---FLEET\n{fleet}\n---PORTS\n'

        class FakeStat:
            def __init__(self, mtime):
                self.st_mtime = mtime

        class FakePath:
            def __init__(self, path):
                self._path = str(path)
            def exists(self):
                return True
            def stat(self):
                return FakeStat(now if 'notices.json' in self._path else 0)
            def read_text(self):
                return json.dumps({'matches': {}})
            def __truediv__(self, other):
                return FakePath(f'{self._path}/{other}')

        def fake_call(cmd):
            if 'is-active' in cmd:
                return 0
            if 'is-failed' in cmd and cmd[-1] == 'fleet@images':
                return 0
            return 1

        with patch.object(m, 'guests', lambda: [('120', 'immich')]), \
             patch.object(m, 'read_host', lambda: '---REBOOT\n---IMAGES\n'), \
             patch.object(m, 'read_guest', lambda vmid: guest_out), \
             patch.object(m, 'Path', FakePath), \
             patch.object(m.subprocess, 'call', fake_call):
            urgent, _, _, _ = m.collect({}, now, False)
        self.assertIn('fleet@images failed. Inspect the system journal.', urgent)
        self.assertNotIn('images job overdue. Check fleet@images.', urgent)
        self.assertIn('security job overdue. Check fleet@security.', urgent)

    def test_urgent_alerts_only_on_new_items_and_full_clear(self):
        with tempfile.TemporaryDirectory() as tmp:
            state_path = Path(tmp) / 'state.json'
            sent = []
            with patch.object(m, 'STATE', state_path), \
                 patch.object(m, 'fleet_running', return_value=False), \
                 patch.object(m, 'send', sent.append), \
                 patch.object(m.sys, 'argv', ['update-watch', '--urgent']):
                # 1. Two initial urgent items -> sends alert.
                with patch.object(m, 'collect', return_value=(['a', 'b'], [], [], {})), \
                     patch.object(m.time, 'time', return_value=1000):
                    m.main()
                self.assertEqual(len(sent), 1)
                # 2. Partial recovery ('b' clears, 'a' remains) -> must NOT re-alert.
                with patch.object(m, 'collect', return_value=(['a'], [], [], {})), \
                     patch.object(m.time, 'time', return_value=1900):
                    m.main()
                self.assertEqual(len(sent), 1)
                # 3. Previously cleared item 'b' recurs -> sends alert again.
                with patch.object(m, 'collect', return_value=(['a', 'b'], [], [], {})), \
                     patch.object(m.time, 'time', return_value=2800):
                    m.main()
                self.assertEqual(len(sent), 2)
                # 4. All urgent items clear -> sends 'Previous urgent alerts cleared'.
                with patch.object(m, 'collect', return_value=([], [], [], {})), \
                     patch.object(m.time, 'time', return_value=3700):
                    m.main()
                self.assertEqual(len(sent), 3)
                self.assertIn('Previous urgent alerts cleared', sent[-1])

if __name__ == '__main__':
    unittest.main()
