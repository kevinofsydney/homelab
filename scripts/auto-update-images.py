#!/usr/bin/env python3
"""Weekly automatic container image updates for low-risk apps, with health check and rollback.

Runs as root from homelab-auto-update.service on each app VM that has
/etc/homelab-auto-update.json (examples in config/auto-update/). For each listed service it
pulls the tracked tag. When the tag points at a new image it:

1. stops the service and copies its small state files (SQLite databases, config) aside;
2. pins the new digest in <compose_dir>/auto-update.yml, which the app's deploy script layers
   over the reviewed compose.yml, so a reboot keeps the update;
3. runs the deploy script and waits for every updated container to report healthy;
4. if that fails, stops the updated services, puts the state files back, restores the previous
   auto-update.yml and deploys again.

Results go to /var/lib/homelab-auto-update/report.json. The Proxmox host's update-watch reads
that file through the guest agent and includes updates and failures in its Telegram alert, so
the VM needs no credentials to report. Only list apps here whose updates are routine; databases,
Immich and n8n stay manual.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import shutil
import subprocess
import sys
import time
from pathlib import Path

CONFIG = Path("/etc/homelab-auto-update.json")
STATE_DIR = Path("/var/lib/homelab-auto-update")
BACKUP_DIR = Path("/var/backups/homelab-auto-update")
KEEP_BACKUPS = 4
HEALTH_TIMEOUT = 300


def run(cmd: list[str], check: bool = False, timeout: int = 900) -> subprocess.CompletedProcess:
    print("+", " ".join(cmd), flush=True)
    result = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    output = (result.stdout + result.stderr).strip()
    if output:
        print(output[-3000:], flush=True)
    if check and result.returncode != 0:
        raise RuntimeError(f"{' '.join(cmd[:3])} failed with exit {result.returncode}")
    return result


def docker_inspect(kind: str, ref: str, fmt: str) -> str:
    return run(["docker", kind, "inspect", "--format", fmt, ref], check=True).stdout.strip()


def describe(image_id: str, tag: str) -> str:
    """A readable version: the OCI version label if the image has one, else tag plus short digest."""
    version = docker_inspect("image", image_id, '{{index .Config.Labels "org.opencontainers.image.version"}}')
    if version and version != "<no value>":
        return version
    return f"{tag.rsplit(':', 1)[-1]} ({image_id.split(':')[-1][:12]})"


def repo_digest(image_id: str, track: str) -> str:
    """The pullable repo@sha256 reference for the image the tracked tag now points at."""
    digests = json.loads(docker_inspect("image", image_id, "{{json .RepoDigests}}") or "[]")
    repo = track.rsplit(":", 1)[0]
    short = repo.split("/", 1)[1] if repo.startswith("docker.io/") else repo
    for digest in digests:
        if digest.split("@")[0] in (repo, short):
            return f"{repo}@{digest.split('@')[1]}"
    if digests:
        return digests[0]
    raise RuntimeError(f"no registry digest for {track}")


def mount_source(container: str, destination: str) -> Path:
    mounts = json.loads(docker_inspect("container", container, "{{json .Mounts}}"))
    for mount in mounts:
        if mount.get("Destination") == destination:
            return Path(mount["Source"])
    raise RuntimeError(f"no mount at {destination}")


def backup_files(source: Path, patterns: list[str], dest: Path) -> list[str]:
    dest.mkdir(parents=True, mode=0o700)
    copied = []
    for pattern in patterns:
        for path in sorted(source.glob(pattern)):
            if path.is_file():
                target = dest / path.relative_to(source)
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(path, target)
                copied.append(str(path.relative_to(source)))
    (dest / "files.json").write_text(json.dumps({"source": str(source), "files": copied}))
    return copied


def restore_files(dest: Path) -> None:
    meta = json.loads((dest / "files.json").read_text())
    source = Path(meta["source"])
    for name in meta["files"]:
        shutil.copy2(dest / name, source / name)
    # SQLite journal files that appeared after the backup belong to the new version's database.
    for name in meta["files"]:
        if name.endswith(".db"):
            for suffix in ("-wal", "-shm"):
                extra = source / f"{name}{suffix}"
                if extra.exists() and f"{name}{suffix}" not in meta["files"]:
                    extra.unlink()


def prune_backups(service_dir: Path) -> None:
    runs = sorted(p for p in service_dir.iterdir() if p.is_dir()) if service_dir.exists() else []
    for old in runs[:-KEEP_BACKUPS]:
        shutil.rmtree(old)


def read_override(path: Path) -> dict:
    return json.loads(path.read_text()) if path.exists() else {"services": {}}


def write_override(path: Path, data: dict | None) -> None:
    if data is None or not data.get("services"):
        path.unlink(missing_ok=True)
        return
    tmp = path.with_suffix(".tmp")
    # JSON is valid YAML, so Compose reads this file as an override.
    tmp.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n")
    tmp.chmod(0o644)
    tmp.replace(path)


def with_images(override: dict, images: dict[str, str]) -> dict:
    services = {name: dict(spec) for name, spec in override.get("services", {}).items()}
    for name, image in images.items():
        services.setdefault(name, {})["image"] = image
    return {"services": services}


def container_of(app: dict, service: str) -> str | None:
    ids = run([*app["compose"], "ps", "-q", service]).stdout.split()
    return ids[0] if ids else None


def wait_healthy(app: dict, services: list[str], timeout: int = HEALTH_TIMEOUT) -> list[str]:
    """Return the services that did not become healthy (or running, without a health check)."""
    deadline = time.monotonic() + timeout
    pending = list(services)
    while pending and time.monotonic() < deadline:
        still = []
        for service in pending:
            container = container_of(app, service)
            status = ""
            if container:
                status = docker_inspect(
                    "container", container,
                    "{{if .State.Health}}{{.State.Health.Status}}{{else}}{{.State.Status}}{{end}}")
            if status not in ("healthy", "running"):
                still.append(service)
        pending = still
        if pending:
            time.sleep(10)
    return pending


def update_app(app: dict, stamp: str, dry_run: bool) -> dict:
    result = {"updated": [], "failed": [], "current": []}
    override_path = Path(app["compose_dir"]) / "auto-update.yml"
    candidates = []
    for service, spec in app["services"].items():
        container = container_of(app, service)
        if not container:
            result["failed"].append(f"{service}: not running, skipped")
            continue
        running_id = docker_inspect("container", container, "{{.Image}}")
        if run(["docker", "pull", "-q", spec["track"]]).returncode != 0:
            result["failed"].append(f"{service}: could not pull {spec['track']}")
            continue
        new_id = docker_inspect("image", spec["track"], "{{.Id}}")
        if new_id == running_id:
            result["current"].append(service)
            continue
        running_ref = docker_inspect("container", container, "{{.Config.Image}}").split("@")[0]
        old = describe(running_id, running_ref if ":" in running_ref.split("/")[-1] else spec["track"])
        new = describe(new_id, spec["track"])
        if old == new:  # a rebuild of the same version
            old, new = f"{old} ({running_id[7:19]})", f"{new} ({new_id[7:19]})"
        candidates.append({
            "service": service, "spec": spec, "container": container,
            "old": old, "new": new, "image": repo_digest(new_id, spec["track"]),
        })
    if not candidates or dry_run:
        result["updated"] = [f"{c['service']} {c['old']} -> {c['new']} (dry run)" for c in candidates] if dry_run else []
        return result

    names = [c["service"] for c in candidates]
    run([*app["compose"], "stop", *names], check=True)
    for c in candidates:
        c["backup"] = BACKUP_DIR / c["service"] / stamp
        source = mount_source(c["container"], c["spec"]["data"])
        backup_files(source, c["spec"].get("backup", []), c["backup"])

    previous = read_override(override_path) if override_path.exists() else None
    write_override(override_path, with_images(previous or {}, {c["service"]: c["image"] for c in candidates}))
    deployed = run(app["deploy"], timeout=900).returncode == 0
    unhealthy = wait_healthy(app, names) if deployed else names

    if not unhealthy:
        result["updated"] = [f"{c['service']} {c['old']} -> {c['new']}" for c in candidates]
        for c in candidates:
            prune_backups(BACKUP_DIR / c["service"])
        run(["docker", "image", "prune", "-f"])
        return result

    # Roll back every service updated in this run: the app's services start together.
    run([*app["compose"], "stop", *names])
    for c in candidates:
        restore_files(c["backup"])
    write_override(override_path, previous)
    rolled_back = run(app["deploy"], timeout=900).returncode == 0 and not wait_healthy(app, names)
    outcome = "rolled back, healthy again" if rolled_back else "ROLLBACK ALSO FAILED, app needs attention"
    for c in candidates:
        reason = "unhealthy" if c["service"] in unhealthy else "updated with an unhealthy service"
        result["failed"].append(f"{c['service']} {c['old']} -> {c['new']}: {reason}; {outcome}")
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--dry-run", action="store_true", help="pull and compare only; change nothing")
    parser.add_argument("--config", type=Path, default=CONFIG)
    args = parser.parse_args()

    config = json.loads(args.config.read_text())
    stamp = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    report = {"finished_at": None, "updated": [], "failed": []}
    for app in config["apps"]:
        try:
            outcome = update_app(app, stamp, args.dry_run)
        except Exception as exc:  # report and move on to the next app
            outcome = {"updated": [], "failed": [f"{app['name']}: {exc}"]}
        report["updated"] += outcome["updated"]
        report["failed"] += outcome["failed"]

    report["finished_at"] = dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")
    print(json.dumps(report), flush=True)
    if not args.dry_run:
        STATE_DIR.mkdir(mode=0o755, exist_ok=True)
        tmp = STATE_DIR / "report.tmp"
        tmp.write_text(json.dumps(report) + "\n")
        tmp.chmod(0o644)
        tmp.replace(STATE_DIR / "report.json")
    return 1 if report["failed"] else 0


if __name__ == "__main__":
    sys.exit(main())
