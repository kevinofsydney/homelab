import json
import unittest
from unittest.mock import patch
from scripts import ha_approval as a
from scripts import ha_claim as client


class ApprovalTests(unittest.TestCase):
    def setUp(self):
        self.now = 1797000000
        self.g = a.Gate(self.now + 1000)

    def test_allowlist_and_decision(self):
        t = self.now
        self.assertIsNone(self.g.propose("shell", t))
        rid = self.g.propose("test", t)
        nonce = self.g.request["nonce"]
        self.assertEqual(self.g.take(t), "none")
        self.assertFalse(self.g.decide(rid, "wrong", "approve", t))
        self.assertFalse(self.g.decide("wrong", nonce, "approve", t))
        self.assertIsNone(self.g.propose("study_lamp_on", t + 31))
        self.assertTrue(self.g.decide(rid, nonce, "approve", t + 32))
        self.assertFalse(self.g.decide(rid, nonce, "approve", t + 33))
        self.assertEqual(self.g.take(t + 34), f"{rid}:test:{t+120}")
        self.assertEqual(self.g.take(t + 35), "none")
        self.g.ack("bad", t + 36)
        self.assertEqual(self.g.request["state"], "claimed")
        self.g.ack(rid, t + 36)
        self.assertEqual(self.g.request["state"], "completed")

    def test_expiry_denial_and_restart(self):
        t = self.now
        rid = self.g.propose("test", t)
        nonce = self.g.request["nonce"]
        self.assertTrue(self.g.decide(rid, nonce, "deny", t))
        self.assertEqual(self.g.take(t), "none")
        self.assertIsNone(self.g.propose("test", t + 1))
        rid = self.g.propose("test", t + 31)
        self.assertFalse(self.g.decide(rid, self.g.request["nonce"], "approve", t+151))
        self.assertIsNone(self.g.propose("test", t + 1000))
        self.assertEqual(a.Gate(t+1000).take(t), "none")

    def test_identity(self):
        with patch.dict(a.os.environ, OWNER_ID="42", AGENT_NODE="agent"):
            for node, owner, agent in [
                (dict(User=42, StableID="phone"), True, False),
                (dict(User=42, StableID="agent", Tags=["tag:hermes"]), False, True),
                (dict(User=123, StableID="guest"), False, False),
                (dict(User=42, StableID="other", Tags=["tag:hermes"]), False, False)]:
                with patch.object(a.subprocess, "check_output", return_value=json.dumps(dict(Node=node))):
                    self.assertEqual(a.identity("test", "owner"), owner)
                    self.assertEqual(a.identity("test", "agent"), agent)

    def test_signed_poll(self):
        t = self.now
        with patch.object(a, "key", b"x"*32, create=True), patch.object(a, "gate", self.g, create=True):
            msg = str(t) + ":" + "a"*32 + ":poll"
            wire = msg + ":" + a.mac("request:" + msg)
            self.assertIsNone(a.exchange(wire, t + 11))
            self.assertIsNone(a.exchange(wire.replace("a", "b"), t))
            self.assertTrue(a.exchange(wire, t).startswith("none:"))
            self.assertIsNone(a.exchange(wire, t))

    def test_reject_forged_reply(self):
        with patch.object(client.http.client, "HTTPConnection") as conn:
            response = conn.return_value.getresponse.return_value
            response.status = 200
            response.read.return_value = b"forgery:bad"
            with self.assertRaises(ValueError):
                client.exchange("test", b"x"*32, "poll", 4102444800)
    def test_automation_matches_fixed_actions(self):
        from pathlib import Path
        cfg = json.loads((Path(__file__).resolve().parents[1] /
                          "config/ha-trial-actions.json.example").read_text())
        branches = cfg["actions"][4]["choose"]
        self.assertEqual(len(branches), len(a.ACTIONS)-1)
        self.assertEqual({b["conditions"].split("'")[1] for b in branches},
                         set(a.ACTIONS) - {"test"})
        for branch in branches:
            call, = branch["sequence"]
            self.assertIn(call["action"], {"light.turn_on", "light.turn_off", "switch.turn_on",
                                           "switch.turn_off", "homeassistant.reload_config_entry"})
            self.assertRegex(call["target"]["entity_id"], r"^(light|switch|media_player)\.replace_\d+$")

    def test_round_trip(self):
        import time
        now = int(time.time())
        gate = a.Gate(now+600)
        rid = gate.propose("test", now)
        gate.decide(rid, gate.request["nonce"], "approve", now)
        secret = b"k" * 32
        with patch.object(a, "key", secret, create=True), patch.object(a, "gate", gate, create=True), \
                patch.object(client.http.client, "HTTPConnection") as connection:
            conn = connection.return_value
            res = conn.getresponse.return_value
            res.status = 200
            res.read.side_effect = lambda size: a.exchange(conn.request.call_args.args[2], now).encode()
            claim = client.exchange("test", secret, "poll", now+600)
            self.assertEqual(claim, f"{rid}:test:{now+120}")
            self.assertEqual(client.exchange("test", secret, "poll", now+600), "")
            client.exchange("test", secret, rid, now+600)
            self.assertEqual(gate.request["state"], "completed")

    def test_requires_completed_preflight(self):
        t = self.now
        self.assertIsNone(self.g.propose("bedroom_lamp_on", t))
        rid = self.g.propose("test", t)
        self.g.decide(rid, self.g.request["nonce"], "approve", t)
        self.g.take(t)
        self.assertFalse(self.g.tested)
        self.g.ack(rid, t+1)
        self.assertTrue(self.g.propose("bedroom_lamp_on", t+31))
        self.assertFalse(a.Gate(t+1000).tested)
