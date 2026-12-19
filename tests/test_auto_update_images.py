import importlib.util
import json
from pathlib import Path
import subprocess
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
                self.assertTrue(app["compose_dir"].startswith("/opt/homelab/"))
                self.assertEqual(app["deploy"][-1], "--apply")
                for snap in app.get("snapshot", []):
                    self.assertIn(snap["service"], self._compose_services(app))
                    self.assertTrue(snap["path"].startswith("/"))
                for name, service in app["services"].items():
                    if "track" in service:
                        self.assertIn(":", service["track"].split("/")[-1])
                    else:
                        self.assertNotIn(":", service["image"].split("/")[-1])
                        if "same_version_as" in service:
                            self.assertIn(service["same_version_as"], app["services"])
                        else:
                            self.assertIn(service["allow"], ("patch", "minor"))
                    if "backup" in service:
                        self.assertTrue(service["data"].startswith("/"))
                    self.assertIn(name, self._compose_services(app))

    @staticmethod
    def _compose_services(app):
        """Service names in the repository's compose file for this app."""
        local = {"/opt/homelab/n8n": "compose/n8n"}.get(app["compose_dir"],
                                                        app["compose_dir"].replace("/opt/homelab/", ""))
        text = (ROOT / local / "compose.yml").read_text()
        return {line.strip()[:-1] for line in text.splitlines()
                if line.startswith("  ") and not line.startswith("   ") and line.rstrip().endswith(":")}


class VersionTests(unittest.TestCase):
    TAGS = ["v3.3.5", "v3.3.6", "v3.4.0", "v3.4.2", "v4.0.0", "v3.5.0-rc1", "release", "3.9.9", "commit-abc"]

    def test_patch_is_taken_at_once_and_new_minor_waits(self):
        seen = {}
        tag, waiting = m.choose_version("v3.3.5", self.TAGS, "minor", 2, seen, now=1000.0)
        self.assertEqual(tag, "v3.3.6")
        self.assertEqual(waiting, ["v3.4.0", "v3.4.2"])
        self.assertNotIn("v4.0.0", seen)  # majors are ignored entirely
        tag, waiting = m.choose_version("v3.3.5", self.TAGS, "minor", 2, seen, now=1000.0 + 2 * 86400)
        self.assertEqual((tag, waiting), ("v3.4.2", []))

    def test_patch_policy_never_changes_minor(self):
        tag, waiting = m.choose_version("v3.3.5", self.TAGS, "patch", 0, {}, now=0.0)
        self.assertEqual((tag, waiting), ("v3.3.6", []))

    def test_current_and_unversioned(self):
        self.assertEqual(m.choose_version("3.6.1", ["3.6.0", "3.6.1", "latest"], "minor", 0, {}, 0.0), (None, []))
        with self.assertRaises(RuntimeError):
            m.choose_version("latest", self.TAGS, "minor", 0, {}, 0.0)

    def test_tag_of(self):
        self.assertEqual(m.tag_of("ghcr.io/immich-app/immich-server:v3.3.5@sha256:ab"), "v3.3.5")
        self.assertEqual(m.tag_of("localhost:5000/app@sha256:ab"), None)
        self.assertEqual(m.tag_of("n8nio/n8n:3.6.0"), "3.6.0")


class RegistryTests(unittest.TestCase):
    def test_registry_ref(self):
        self.assertEqual(m.registry_ref("ghcr.io/paperless-ngx/paperless-ngx"),
                         ("ghcr.io", "paperless-ngx/paperless-ngx"))
        self.assertEqual(m.registry_ref("docker.io/n8nio/n8n"), ("registry-1.docker.io", "n8nio/n8n"))
        self.assertEqual(m.registry_ref("valkey"), ("registry-1.docker.io", "library/valkey"))

    def test_list_tags_follows_token_challenge_and_pages(self):
        calls = []
        responses = [
            (401, {"WWW-Authenticate": 'Bearer realm="https://auth.example/token",service="reg"'}, b""),
            (200, {}, b'{"token": "t"}'),
            (200, {"Link": '</v2/org/app/tags/list?n=1000&last=b>; rel="next"'}, b'{"tags": ["a", "b"]}'),
            (200, {}, b'{"tags": ["c"]}'),
        ]

        def fake_get(url, token=None):
            calls.append((url, token))
            return responses[len(calls) - 1]

        with patch.object(m, "http_get", fake_get):
            self.assertEqual(m.list_tags("ghcr.io/org/app"), ["a", "b", "c"])
        self.assertIn("scope=repository%3Aorg%2Fapp%3Apull", calls[1][0])
        self.assertEqual(calls[3], ("https://ghcr.io/v2/org/app/tags/list?n=1000&last=b", "t"))

    def test_list_tags_waits_and_retries_when_rate_limited(self):
        responses = [(429, {"Retry-After": "7"}, b""), (200, {}, b'{"tags": ["a"]}')]
        sleeps = []
        with patch.object(m, "http_get", lambda url, token=None: responses.pop(0)), \
             patch.object(m.time, "sleep", sleeps.append):
            self.assertEqual(m.list_tags("ghcr.io/org/app"), ["a"])
        self.assertEqual(sleeps, [7])

    def test_list_tags_gives_up_after_repeated_rate_limits(self):
        with patch.object(m, "http_get", lambda url, token=None: (429, {}, b"")), \
             patch.object(m.time, "sleep", lambda s: None):
            with self.assertRaises(RuntimeError):
                m.list_tags("ghcr.io/org/app")

    def test_list_tags_refuses_plain_http_realm(self):
        with patch.object(m, "http_get", lambda url, token=None: (401, {"WWW-Authenticate": 'Bearer realm="http://x"'}, b"")):
            with self.assertRaises(RuntimeError):
                m.list_tags("ghcr.io/org/app")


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


class FlowTests(unittest.TestCase):
    """update_app with Docker, the registry and the deploy script replaced by fakes."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.app = {
            "name": "immich", "compose_dir": str(root), "compose": ["compose"], "deploy": ["deploy", "--apply"],
            "snapshot": [{"service": "database", "path": "/var/lib/postgresql/data"}],
            "services": {
                "immich-server": {"image": "ghcr.io/x/server", "allow": "minor"},
                "immich-machine-learning": {"image": "ghcr.io/x/ml", "same_version_as": "immich-server"},
            },
        }
        self.commands, self.restored, self.healthy, self.ml_fails = [], [], True, False
        (root / "auto-update.yml").write_text('{"services": {"immich-server": {"image": "old"}}}')

        def check(app, service, spec, container, seen, now, chosen, result):
            if service == "immich-machine-learning" and self.ml_fails:
                raise RuntimeError("could not pull")
            return {"service": service, "spec": spec, "container": container,
                    "old": "v1.0.0", "new": "v1.0.1", "image": f"{service}:v1.0.1@sha256:n"}

        def fake_run(cmd, check=False, timeout=900):
            self.commands.append(cmd)
            return subprocess.CompletedProcess(cmd, 0, "", "")

        patches = [
            patch.object(m, "BACKUP_DIR", root / "backups"),
            patch.object(m, "deploy_check", lambda app: True),
            patch.object(m, "container_of", lambda app, service: f"id-{service}"),
            patch.object(m, "check_service", check),
            patch.object(m, "mount_source", lambda container, path: Path("/srv/db")),
            patch.object(m, "snapshot_dir", lambda source, dest: None),
            patch.object(m, "restore_dir", lambda dest: self.restored.append(dest.name)),
            patch.object(m, "run", fake_run),
            patch.object(m, "wait_healthy", lambda app, services, timeout=0: [] if self.healthy else services[:1]),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        self.addCleanup(self.tmp.cleanup)

    def override(self):
        return m.read_override(Path(self.app["compose_dir"]) / "auto-update.yml")

    def test_no_stop_when_copy_would_consume_reserve(self):
        self.app.pop("snapshot")
        self.app["services"]["immich-server"].update(data="/db", backup=["*.sqlite"])
        with patch.object(m.shutil, "disk_usage") as usage:
            usage.return_value.free = 100
            result = m.update_app(self.app, "stamp", dry_run=False)
        self.assertIn("left running", result["failed"][0])
        self.assertFalse(any("stop" in cmd for cmd in self.commands))

    def test_incomplete_n8n_copy_does_not_displace_a_backup(self):
        runs = m.BACKUP_DIR / "n8n"
        for name in ("1", "2", "3"):
            (runs / name).mkdir(parents=True)
        for name in ("1", "2"):
            (runs / name / "files.json").touch()
        m.prune_backups(runs, keep=2)
        self.assertTrue((runs / "1").exists())

    def test_partial_copy_is_discarded(self):
        root = Path(self.app["compose_dir"])
        dest = root / "backups" / "stamp"
        with patch.object(m.shutil, "copy2", side_effect=OSError("full")):
            with self.assertRaises(OSError):
                m.backup_files(root, ["*.yml"], dest)
        self.assertEqual(list(dest.parent.iterdir()), [])

    def test_healthy_update_pins_both_images(self):
        result = m.update_app(self.app, "20261211T000000Z", dry_run=False)
        self.assertEqual(len(result["updated"]), 2)
        self.assertIn(["compose", "stop"], self.commands)  # whole app stopped for the snapshot
        self.assertEqual(self.override()["services"]["immich-machine-learning"]["image"],
                         "immich-machine-learning:v1.0.1@sha256:n")

    def test_unhealthy_update_restores_database_and_override(self):
        self.healthy = False
        result = m.update_app(self.app, "20261211T000000Z", dry_run=False)
        self.assertEqual(result["updated"], [])
        self.assertTrue(all("ROLLBACK ALSO FAILED" in f for f in result["failed"]))  # stays unhealthy in the fake
        self.assertEqual(self.restored, ["database"])
        self.assertEqual(self.override()["services"]["immich-server"]["image"], "old")

    def test_companion_failure_holds_back_the_leader(self):
        self.ml_fails = True
        result = m.update_app(self.app, "20261211T000000Z", dry_run=False)
        self.assertEqual(result["updated"], [])
        self.assertTrue(any("held back" in f for f in result["failed"]))
        self.assertEqual(self.commands, [])  # nothing stopped

    def test_failed_deploy_check_changes_nothing(self):
        with patch.object(m, "deploy_check", lambda app: False):
            result = m.update_app(self.app, "20261211T000000Z", dry_run=False)
        self.assertIn("deploy check failed", result["failed"][0])
        self.assertEqual(self.commands, [])


class ManifestAndPullTests(unittest.TestCase):
    """Tests for manifest availability checks, companion blocking, and pull retries."""

    def setUp(self):
        self.app = {
            "name": "immich", "compose_dir": "/opt/homelab/compose/immich",
            "compose": ["compose"], "deploy": ["deploy", "--apply"],
            "services": {
                "immich-server": {"image": "ghcr.io/immich-app/immich-server", "allow": "minor",
                                  "minor_wait_days": 1},
                "immich-machine-learning": {"image": "ghcr.io/immich-app/immich-machine-learning",
                                            "same_version_as": "immich-server"},
            },
        }

    def test_low_root_space_blocks_n8n_pull(self):
        with patch.object(m.shutil, "disk_usage") as usage, patch.object(m, "pull_image") as pull:
            usage.return_value.free = (6 << 30) - 1
            with self.assertRaisesRegex(RuntimeError, "before n8n image pull"):
                m.check_service({"name": "n8n"}, "relay",
                                {"image": "n8nio/n8n", "same_version_as": "n8n"},
                                None, {}, 0, {"n8n": "3.7.4"}, {})
            pull.assert_not_called()

    def test_unpublished_manifest_under_24h_waits_without_failing(self):
        seen, chosen = {}, {}
        result = {"updated": [], "failed": [], "current": [], "waiting": []}
        inspects = {
            ("container", "c-srv", "{{.Image}}"): "sha256:old",
            ("container", "c-srv", "{{.Config.Image}}"): "ghcr.io/immich-app/immich-server:v3.4.2@sha256:old",
        }
        with patch.object(m, "docker_inspect", lambda k, r, f: inspects[(k, r, f)]), \
             patch.object(m, "list_tags", lambda img: ["v3.4.3"]), \
             patch.object(m, "manifest_exists", return_value=False), \
             patch.object(m, "pull_image") as pull:
            cand = m.check_service(self.app, "immich-server", self.app["services"]["immich-server"],
                                   "c-srv", seen, 1000.0, chosen, result)
        self.assertIsNone(cand)
        self.assertEqual(chosen["immich-server"], "v3.4.2")
        self.assertTrue(any("v3.4.3: image not yet published" in w for w in result["waiting"]))
        pull.assert_not_called()

    def test_unpublished_manifest_falls_back_to_older_published_tag(self):
        seen, chosen = {}, {}
        result = {"updated": [], "failed": [], "current": [], "waiting": []}
        inspects = {
            ("container", "c-srv", "{{.Image}}"): "sha256:old",
            ("container", "c-srv", "{{.Config.Image}}"): "ghcr.io/immich-app/immich-server:v3.4.2@sha256:old",
            ("image", "ghcr.io/immich-app/immich-server:v3.4.3", "{{.Id}}"): "sha256:new",
            ("image", "sha256:new", "{{json .RepoDigests}}"):
                '["ghcr.io/immich-app/immich-server@sha256:abc"]',
        }
        published = {
            "ghcr.io/immich-app/immich-server:v3.4.3": True,
            "ghcr.io/immich-app/immich-machine-learning:v3.4.3": True,
            "ghcr.io/immich-app/immich-server:v3.4.4": False,
        }
        with patch.object(m, "docker_inspect", lambda k, r, f: inspects[(k, r, f)]), \
             patch.object(m, "list_tags", lambda img: ["v3.4.3", "v3.4.4"]), \
             patch.object(m, "manifest_exists", lambda ref: published.get(ref, False)), \
             patch.object(m, "pull_image") as pull:
            cand = m.check_service(self.app, "immich-server", self.app["services"]["immich-server"],
                                   "c-srv", seen, 1000.0, chosen, result)
        self.assertEqual(cand["new"], "v3.4.3")
        self.assertEqual(chosen["immich-server"], "v3.4.3")
        pull.assert_called_once_with("ghcr.io/immich-app/immich-server:v3.4.3")

    def test_unpublished_manifest_over_24h_raises(self):
        seen = {"ghcr.io/immich-app/immich-server": {"v3.4.3": 1000.0}}
        result = {"updated": [], "failed": [], "current": [], "waiting": []}
        inspects = {
            ("container", "c-srv", "{{.Image}}"): "sha256:old",
            ("container", "c-srv", "{{.Config.Image}}"): "ghcr.io/immich-app/immich-server:v3.4.2@sha256:old",
        }
        with patch.object(m, "docker_inspect", lambda k, r, f: inspects[(k, r, f)]), \
             patch.object(m, "list_tags", lambda img: ["v3.4.3"]), \
             patch.object(m, "manifest_exists", return_value=False):
            with self.assertRaises(RuntimeError):
                m.check_service(self.app, "immich-server", self.app["services"]["immich-server"],
                                "c-srv", seen, 1000.0 + m.MANIFEST_WAIT_HOURS * 3600, {}, result)

    def test_missing_companion_manifest_defers_leader(self):
        seen, chosen = {}, {}
        result = {"updated": [], "failed": [], "current": [], "waiting": []}
        inspects = {
            ("container", "c-srv", "{{.Image}}"): "sha256:old",
            ("container", "c-srv", "{{.Config.Image}}"): "ghcr.io/immich-app/immich-server:v3.4.2@sha256:old",
        }
        published = {
            "ghcr.io/immich-app/immich-server:v3.4.3": True,
            "ghcr.io/immich-app/immich-machine-learning:v3.4.3": False,
        }
        with patch.object(m, "docker_inspect", lambda k, r, f: inspects[(k, r, f)]), \
             patch.object(m, "list_tags", lambda img: ["v3.4.3"]), \
             patch.object(m, "manifest_exists", lambda ref: published[ref]), \
             patch.object(m, "pull_image") as pull:
            cand = m.check_service(self.app, "immich-server", self.app["services"]["immich-server"],
                                   "c-srv", seen, 1000.0, chosen, result)
        self.assertIsNone(cand)
        self.assertEqual(chosen["immich-server"], "v3.4.2")
        pull.assert_not_called()

    def test_leader_pull_failure_skips_companion_check(self):
        called = []

        def check(app, service, spec, container, seen, now, chosen, result):
            called.append(service)
            raise RuntimeError("could not pull ghcr.io/immich-app/immich-server:v3.4.3")

        with patch.object(m, "deploy_check", lambda app: True), \
             patch.object(m, "container_of", lambda app, s: f"id-{s}"), \
             patch.object(m, "check_service", check):
            result = m.update_app(self.app, "20261217T000000Z", dry_run=False)
        self.assertEqual(called, ["immich-server"])
        self.assertEqual(len(result["failed"]), 1)

    def test_pull_image_retries_transient_error(self):
        results = [
            subprocess.CompletedProcess(["docker", "pull"], 1, "", "network blip"),
            subprocess.CompletedProcess(["docker", "pull"], 0, "", ""),
        ]
        sleeps = []
        with patch.object(m, "run", side_effect=results), \
             patch.object(m.time, "sleep", sleeps.append):
            m.pull_image("ghcr.io/immich-app/immich-server:v3.4.3")
        self.assertEqual(sleeps, [m.PULL_RETRY_DELAY])

    def test_manifest_exists_retries_rate_limit_and_succeeds(self):
        results = [
            subprocess.CompletedProcess(["docker", "manifest"], 1, "", "toomanyrequests: retry-after: 1ms"),
            subprocess.CompletedProcess(["docker", "manifest"], 0, "{}", ""),
        ]
        sleeps = []
        with patch.object(m, "run", side_effect=results), \
             patch.object(m.time, "sleep", sleeps.append):
            self.assertTrue(m.manifest_exists("ghcr.io/immich-app/immich-machine-learning:v3.4.3"))
        self.assertEqual(sleeps, [m.MANIFEST_RETRY_DELAY])

    def test_manifest_exists_returns_false_immediately_when_missing(self):
        res = subprocess.CompletedProcess(["docker", "manifest"], 1, "", "no such manifest: ghcr.io/x:v1")
        with patch.object(m, "run", return_value=res), \
             patch.object(m.time, "sleep") as sleep:
            self.assertFalse(m.manifest_exists("ghcr.io/x:v1"))
        sleep.assert_not_called()

    def test_manifest_exists_raises_when_rate_limit_persists(self):
        res = subprocess.CompletedProcess(["docker", "manifest"], 1, "", "toomanyrequests: retry-after: 1ms")
        sleeps = []
        with patch.object(m, "run", return_value=res), \
             patch.object(m.time, "sleep", sleeps.append):
            with self.assertRaises(RuntimeError):
                m.manifest_exists("ghcr.io/immich-app/immich-machine-learning:v3.4.3")
        self.assertEqual(len(sleeps), m.MANIFEST_ATTEMPTS - 1)


if __name__ == "__main__":
    unittest.main()
