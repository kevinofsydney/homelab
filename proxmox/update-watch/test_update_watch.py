import importlib.util
import json
import unittest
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

if __name__ == '__main__':
    unittest.main()
