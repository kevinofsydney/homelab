import importlib.util
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("auto_update_images", ROOT / "scripts" / "auto-update-images.py")
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)


class OverrideTests(unittest.TestCase):
    def test_new_images_merge_into_previous_override(self):
        previous = {"services": {"radarr": {"image": "r@sha256:1"}, "sonarr": {"image": "s@sha256:1"}}}
        merged = m.with_images(previous, {"sonarr": "s@sha256:2", "prowlarr": "p@sha256:1"})
        self.assertEqual(merged["services"]["radarr"]["image"], "r@sha256:1")
        self.assertEqual(merged["services"]["sonarr"]["image"], "s@sha256:2")
        self.assertEqual(previous["services"]["sonarr"]["image"], "s@sha256:1")

    def test_override_round_trip_and_removal(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "auto-update.yml"
            self.assertEqual(m.read_override(path), {"services": {}})
            m.write_override(path, {"services": {"radarr": {"image": "r@sha256:1"}}})
            self.assertEqual(m.read_override(path)["services"]["radarr"]["image"], "r@sha256:1")
            m.write_override(path, None)
            self.assertFalse(path.exists())

    def test_example_configs_are_valid(self):
        for path in (ROOT / "config" / "auto-update").glob("*.json"):
            config = json.loads(path.read_text())
            for app in config["apps"]:
                self.assertTrue(app["compose_dir"].startswith("/opt/homelab/compose/"))
                for service in app["services"].values():
                    self.assertIn(":", service["track"].split("/")[-1])
                    self.assertTrue(service["data"].startswith("/"))


class BackupTests(unittest.TestCase):
    def test_restore_puts_database_back_and_drops_new_journal(self):
        with tempfile.TemporaryDirectory() as tmp:
            source, backup = Path(tmp) / "config", Path(tmp) / "backup"
            source.mkdir()
            (source / "radarr.db").write_text("old")
            (source / "config.xml").write_text("<old/>")
            (source / "logs.txt").write_text("not backed up")
            copied = m.backup_files(source, ["*.db", "*.db-wal", "config.xml"], backup)
            self.assertEqual(sorted(copied), ["config.xml", "radarr.db"])
            (source / "radarr.db").write_text("migrated")
            (source / "radarr.db-wal").write_text("new journal")
            m.restore_files(backup)
            self.assertEqual((source / "radarr.db").read_text(), "old")
            self.assertFalse((source / "radarr.db-wal").exists())

    def test_prune_keeps_the_newest_backups(self):
        with tempfile.TemporaryDirectory() as tmp:
            service = Path(tmp)
            for stamp in ["20261201", "20261208", "20261215", "20261222", "20261229"]:
                (service / stamp).mkdir()
            m.prune_backups(service)
            self.assertEqual(sorted(p.name for p in service.iterdir()),
                             ["20261208", "20261215", "20261222", "20261229"])


class DigestTests(unittest.TestCase):
    def test_repo_digest_keeps_the_tracked_registry_prefix(self):
        with patch.object(m, "docker_inspect", lambda *a: '["linuxserver/radarr@sha256:abc"]'):
            self.assertEqual(m.repo_digest("sha256:id", "docker.io/linuxserver/radarr:latest"),
                             "docker.io/linuxserver/radarr@sha256:abc")
        with patch.object(m, "docker_inspect", lambda *a: '["louislam/uptime-kuma@sha256:def"]'):
            self.assertEqual(m.repo_digest("sha256:id", "louislam/uptime-kuma:2"),
                             "louislam/uptime-kuma@sha256:def")


if __name__ == "__main__":
    unittest.main()
