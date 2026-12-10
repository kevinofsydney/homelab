import importlib.util
import json
import unittest

spec = importlib.util.spec_from_file_location('exposure_watch', 'exposure-watch.py')
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)

GUEST = """---IPV6
2001:db8::5/64
fe80::1/64
fd00::7/64
---SERVE
{"TCP": {"443": {"HTTPS": true}}, "AllowFunnel": {"box.example.ts.net:443": true, "box.example.ts.net:8443": false}}
"""

MAPS = [
    {'proto': 'TCP', 'port': '6881', 'client': '192.0.2.9', 'to': '6881', 'name': 'libtorrent/1.2.18', 'on': '1'},
    {'proto': 'UDP', 'port': '41642', 'client': '192.0.2.4', 'to': '41641', 'name': 'NAT-PMP 41642 udp', 'on': '1'},
    {'proto': 'UDP', 'port': '41647', 'client': '192.0.2.5', 'to': '41641', 'name': 'tailscale-portmap', 'on': '1'},
]


class ExposureWatchTests(unittest.TestCase):
    def test_alert_text_is_ascii_for_telegram(self):
        out = m.ascii_safe('Title\n\u2022 a 1.2\u21921.3, \u2026 \u00e9')
        self.assertEqual(out, 'Title\n- a 1.2->1.3, ... ?')
        out.encode('ascii')

    def test_guest_parse_keeps_only_global_ipv6_and_enabled_funnel(self):
        v6, funnel = m.parse_guest(GUEST)
        # 2001:db8::/32 is documentation space, which Python does not treat as global.
        self.assertEqual(v6, [])
        self.assertEqual(funnel, ['box.example.ts.net:443'])
        v6, _ = m.parse_guest(GUEST.replace('2001:db8::5', '2606:4700::1111'))
        self.assertEqual(v6, ['2606:4700::1111'])

    def test_empty_serve_config_is_not_funnel(self):
        self.assertEqual(m.parse_guest('---IPV6\n---SERVE\n{}\n'), ([], []))
        self.assertEqual(m.parse_guest('---IPV6\n---SERVE\n'), ([], []))

    def test_upnp_ignores_tailscale_and_allowlisted_names(self):
        lines = m.describe_upnp(MAPS, set())
        self.assertEqual(len(lines), 1)
        self.assertIn('TCP 6881→192.0.2.9:6881 "libtorrent/1.2.18"', lines[0])
        self.assertIn('1 port mapping', lines[0])
        self.assertEqual(m.describe_upnp(MAPS, {'libtorrent/1.2.18'}), [])
        self.assertEqual(m.describe_upnp(None, set()), [])

    def test_internetdb_ports_vulns_and_allowlist(self):
        rec = {'ports': [6881], 'vulns': []}
        self.assertEqual(m.describe_internetdb('Home IPv4', rec, set()),
                         ['• Home IPv4: Shodan sees open port 6881 (BitTorrent).'])
        self.assertEqual(m.describe_internetdb('Home IPv4', rec, {6881}), [])
        lines = m.describe_internetdb('Home IPv4', {'ports': [443, 8080], 'vulns': ['CVE-1', 'CVE-2']}, set())
        self.assertEqual(lines[0], '• Home IPv4: Shodan sees open ports 443, 8080.')
        self.assertIn('2 known vulnerabilities', lines[1])
        self.assertEqual(m.describe_internetdb('Home IPv4', {}, set()), [])

    def test_decide_alerts_on_change_weekly_and_once_when_clear(self):
        lines = ['• Home IPv4: Shodan sees open port 6881 (BitTorrent).']
        msg, state = m.decide(lines, {}, 1000)
        self.assertTrue(msg.startswith('Homelab internet exposure needs a look'))
        msg2, state2 = m.decide(lines, state, 1000 + 86400)
        self.assertEqual(msg2, '')
        self.assertEqual(state2, state)
        msg3, _ = m.decide(lines, state, 1000 + 7 * 86400)
        self.assertTrue(msg3)
        clear, cleared = m.decide([], state, 2000)
        self.assertIn('all clear', clear)
        self.assertEqual(m.decide([], cleared, 3000)[0], '')

    def test_message_never_contains_raw_public_address(self):
        # Labels, not addresses, identify the home connection in alerts.
        lines = m.describe_internetdb('Home IPv4', {'ports': [22], 'ip': '198.51.100.7'}, set())
        self.assertNotIn('198.51.100.7', json.dumps(lines))


if __name__ == '__main__':
    unittest.main()
