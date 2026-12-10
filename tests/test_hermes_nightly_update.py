import datetime as dt
import importlib.util
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[1]


def load(name, filename):
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / "hermes" / filename)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


update = load("nightly_update", "nightly-update.py")
report = load("nightly_update_report", "nightly-update-report.py")

NOW = dt.datetime(2026, 12, 10, 16, 0, tzinfo=dt.timezone.utc)


def sample(**overrides):
    base = {
        "finished_at": "2026-12-10T15:10:00+00:00",
        "boot_id": "old-boot",
        "kernel": "7.0.0-48-generic",
        "packages_changed": 5,
        "major": [],
        "hermes": {"before": "v1.0.0", "after": "v1.0.0"},
        "reboot": None,
        "release": None,
        "failures": [],
    }
    base.update(overrides)
    return base


class UpdateTests(unittest.TestCase):
    def test_parse_dpkg_keeps_installed_packages_only(self):
        text = "ii \tlibc6\t2.41-1\nrc \told-pkg\t1.0\nii \tvim\t9.1\n"
        self.assertEqual(update.parse_dpkg(text), {"libc6": "2.41-1", "vim": "9.1"})

    def test_only_major_packages_are_listed(self):
        before = {"libc6": "1", "vim": "1", "tailscale": "1.90"}
        after = {"libc6": "2", "vim": "2", "tailscale": "1.90",
                 "linux-image-7.0.0-49-generic": "7.0.0-49.49"}
        changed, major = update.package_changes(before, after)
        self.assertEqual(changed, ["libc6", "linux-image-7.0.0-49-generic", "vim"])
        self.assertEqual(major, ["libc6 1 -> 2", "linux-image-7.0.0-49-generic 7.0.0-49.49 (new)"])

    def test_python_minor_package_is_major(self):
        self.assertTrue(update.is_major("python3.14"))
        self.assertFalse(update.is_major("python3-yaml"))


class ReportTests(unittest.TestCase):
    def test_minor_updates_stay_quiet(self):
        message, marker = report.compose(sample(), NOW, "", "old-boot", "k")
        self.assertEqual(message, "")
        self.assertEqual(marker, "2026-12-10T15:10:00+00:00")

    def test_major_change_and_reboot_are_reported_once(self):
        data = sample(major=["tailscale 1.90 -> 1.92"], reboot="rebooting",
                      hermes={"before": "v1.0.0", "after": "v1.0.1"})
        message, marker = report.compose(data, NOW, "", "new-boot", "7.0.0-49-generic")
        self.assertIn("Hermes v1.0.0 -> v1.0.1", message)
        self.assertIn("tailscale 1.90 -> 1.92", message)
        self.assertIn("back online on kernel 7.0.0-49-generic", message)
        again, _ = report.compose(data, NOW, marker, "new-boot", "7.0.0-49-generic")
        self.assertEqual(again, "")

    def test_reboot_that_did_not_happen_is_flagged(self):
        message, _ = report.compose(sample(reboot="rebooting"), NOW, "", "old-boot", "k")
        self.assertIn("has not restarted", message)

    def test_failures_and_new_release_are_reported(self):
        data = sample(failures=["apt-get full-upgrade failed twice"], release="26.10")
        message, _ = report.compose(data, NOW, "", "old-boot", "k")
        self.assertIn("FAILED: apt-get full-upgrade failed twice", message)
        self.assertIn("Ubuntu 26.10 is available", message)

    def test_stale_or_missing_report_warns_once(self):
        old = sample(finished_at="2026-12-08T15:10:00+00:00")
        message, marker = report.compose(old, NOW, "", "old-boot", "k")
        self.assertIn("has not run since 2026-12-08", message)
        self.assertEqual(report.compose(old, NOW, marker, "old-boot", "k")[0], "")
        message, marker = report.compose(None, NOW, "", "old-boot", "k")
        self.assertIn("no report found", message)
        self.assertEqual(report.compose(None, NOW, marker, "old-boot", "k")[0], "")

    def test_messages_are_ascii(self):
        data = sample(major=["libc6 1 -> 2"], reboot="pending", release="26.10",
                      failures=["x"], hermes={"before": "v1", "after": "v2"})
        message, _ = report.compose(data, NOW, "", "old-boot", "k")
        message.encode("ascii")


if __name__ == "__main__":
    unittest.main()
