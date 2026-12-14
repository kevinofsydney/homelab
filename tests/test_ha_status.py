import unittest
from scripts.ha_status import ALLOWED, report, validate


class TrialStatus(unittest.TestCase):
    def setUp(self):
        self.data = dict.fromkeys(ALLOWED, "on")
        self.data.update(player="idle", sun="above_horizon", session="idle",
                         brightness=0, sample=500, last_trigger=100)

    def test_valid(self):
        self.assertEqual(report(validate(self.data, 500), 510)["overall"], "ok")
        self.data["player"] = "unavailable"
        self.assertEqual(report(self.data, 530)["unavailable"], ["player"])

    def test_expired(self):
        self.assertNotIn("states", report(self.data, 681))
        self.assertEqual(report(None, 0)["overall"], "waiting")

    def test_reject_unexpected_data(self):
        for patch in ({"log": "private"}, {"player": "movie title"}, {"sample": 1},
                      {"brightness": True}, {"brightness": 256}, {"session": ["idle"]}):
            with self.assertRaises(ValueError):
                validate(self.data | patch, 500)
        del self.data["player"]
        with self.assertRaises(ValueError):
            validate(self.data, 500)
