#!/usr/bin/env python3
"""Daily automatic container image updates, with backups, a health check and rollback.

Runs as root from homelab-auto-update.service on each app VM that has
/etc/homelab-auto-update.json (examples in config/auto-update/). A service either follows a
moving tag ("track", e.g. linuxserver's :latest) or follows version numbers ("image" plus
"allow"): the newest x.y.z tag in its registry within the same major version. Patch releases
are taken at the next run; a newer minor version only once it has been seen for
"minor_wait_days", so a broken release is usually replaced before it is installed. Major
versions are never taken automatically; update-watch keeps reporting them.
"same_version_as" keeps companion images on the leader's version (Immich's server and
machine-learning images; n8n and its relay).

Before changing an app it runs the deploy script without --apply; if that fails (NAS mount
missing, placeholder secrets), nothing is stopped. When there is an update it:

1. stops the services (the whole app when it has "snapshot" directories, so databases are
   consistent), copies the listed state files, and copies each snapshot directory (such as a
   PostgreSQL data directory) to /var/backups/homelab-auto-update/;
2. pins the new image in <compose_dir>/auto-update.yml, which the app's deploy script layers
   over the reviewed compose.yml, so a reboot keeps the update;
3. runs the deploy script and waits for every updated container to report healthy;
4. on failure, stops the app, puts the files and directories back, restores the previous
   auto-update.yml and deploys again.

Results go to /var/lib/homelab-auto-update/report.json. The Proxmox host's update-watch reads
that file through the guest agent and includes updates and failures in its Telegram alert, so
the VM needs no credentials to report.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

CONFIG = Path("/etc/homelab-auto-update.json")
STATE_DIR = Path("/var/lib/homelab-auto-update")
SEEN_FILE = STATE_DIR / "seen.json"
BACKUP_DIR = Path("/var/backups/homelab-auto-update")
KEEP_BACKUPS = 4
HEALTH_TIMEOUT = 300
RATE_LIMIT_RETRIES = 5  # registry 429s, waiting up to 5 minutes each
MANIFEST_WAIT_HOURS = 24
MANIFEST_ATTEMPTS = 4
MANIFEST_RETRY_DELAY = 5
MANIFEST_MISSING_MARKERS = ("no such manifest", "manifest unknown", "not found")
PULL_ATTEMPTS = 3
PULL_RETRY_DELAY = 15
FREE_SPACE_MARGIN = 1 << 30  # keep 1 GiB free after a snapshot
VERSION_TAG = re.compile(r"^(v?)(\d+)\.(\d+)\.(\d+)$")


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


def manifest_exists(ref: str) -> bool:
    """Return True if the image manifest exists in the remote registry."""
    last_line = "unknown error"
    for attempt in range(MANIFEST_ATTEMPTS):
        res = run(["docker", "manifest", "inspect", ref], timeout=60)
        if res.returncode == 0:
            return True
        combined = (res.stdout + "\n" + res.stderr).strip()
        if any(marker in combined.lower() for marker in MANIFEST_MISSING_MARKERS):
            return False
        lines = [line.strip() for line in combined.splitlines() if line.strip()]
        if lines:
            last_line = lines[-1]
        if attempt < MANIFEST_ATTEMPTS - 1:
            time.sleep(MANIFEST_RETRY_DELAY * (attempt + 1))
    raise RuntimeError(f"could not inspect manifest {ref}: {last_line}")


def pull_image(ref: str) -> None:
    """Pull an image with bounded retries on transient registry/network failures."""
    for attempt in range(PULL_ATTEMPTS):
        if run(["docker", "pull", "-q", ref]).returncode == 0:
            return
        if attempt < PULL_ATTEMPTS - 1:
            time.sleep(PULL_RETRY_DELAY)
    raise RuntimeError(f"could not pull {ref}")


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


def tag_of(ref: str) -> str | None:
    """The tag in an image reference such as repo:tag@sha256:..., or None."""
    name = ref.split("@", 1)[0]
    last = name.rsplit("/", 1)[-1]
    return last.rsplit(":", 1)[1] if ":" in last else None


# --- Version selection -------------------------------------------------------------------

def parse_version(tag: str | None) -> tuple[str, tuple[int, int, int]] | None:
    match = VERSION_TAG.match(tag or "")
    if not match:
        return None
    return match.group(1), (int(match.group(2)), int(match.group(3)), int(match.group(4)))


def choose_version(current_tag: str | None, tags: list[str], allow: str, minor_wait_days: float,
                   first_seen: dict[str, float], now: float) -> tuple[str | None, list[str]]:
    """Pick the newest allowed tag. Returns (tag or None, newer minor tags still waiting).

    Records when each newer tag was first seen in first_seen (mutated). Only plain x.y.z tags
    with the same "v" prefix and major version count; allow="patch" also keeps the minor.
    """
    parsed = parse_version(current_tag)
    if not parsed:
        raise RuntimeError(f"running tag {current_tag!r} is not an x.y.z version")
    prefix, current = parsed
    best: tuple[int, int, int] | None = None
    best_tag = None
    waiting = []
    for tag in tags:
        candidate = parse_version(tag)
        if not candidate or candidate[0] != prefix:
            continue
        version = candidate[1]
        if version <= current or version[0] != current[0]:
            continue
        first_seen.setdefault(tag, now)
        if version[1] != current[1]:
            if allow == "patch":
                continue
            if now - first_seen[tag] < minor_wait_days * 86400:
                waiting.append(tag)
                continue
        if best is None or version > best:
            best, best_tag = version, tag
    waiting.sort(key=lambda t: parse_version(t)[1])
    return best_tag, waiting


# --- Registry tag listing (anonymous, read-only) -----------------------------------------

def registry_ref(image: str) -> tuple[str, str]:
    """Split ghcr.io/org/app or docker.io/org/app (or org/app) into registry host and repository."""
    first, _, rest = image.partition("/")
    if rest and ("." in first or ":" in first or first == "localhost"):
        host, repo = first, rest
    else:
        host, repo = "docker.io", image
    if host == "docker.io":
        host = "registry-1.docker.io"
        if "/" not in repo:
            repo = f"library/{repo}"
    return host, repo


def bearer_challenge(header: str) -> dict[str, str]:
    if not header.lower().startswith("bearer "):
        return {}
    return dict(re.findall(r'(\w+)="([^"]*)"', header))


def next_link(header: str) -> str | None:
    match = re.search(r'<([^>]+)>;\s*rel="next"', header or "")
    return match.group(1) if match else None


def http_get(url: str, token: str | None = None) -> tuple[int, dict, bytes]:
    headers = {"Accept": "application/json", "User-Agent": "homelab-auto-update"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    request = urllib.request.Request(url, headers=headers)
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            return response.status, response.headers, response.read()
    except urllib.error.HTTPError as exc:
        return exc.code, exc.headers, exc.read()


def list_tags(image: str) -> list[str]:
    if image == "ghcr.io/immich-app/immich-server":
        # The registry also lists hundreds of thousands of CI builds. Resolve stable
        # releases first, then require both actual images before stopping anything.
        status, _, raw = http_get("https://api.github.com/repos/immich-app/immich/releases?per_page=60")
        if status != 200:
            raise RuntimeError(f"Immich releases unavailable (HTTP {status})")
        tags = [r["tag_name"] for r in json.loads(raw)
                if not r["draft"] and not r["prerelease"] and parse_version(r["tag_name"])]
        if not tags:
            raise RuntimeError("no stable Immich tags")
        return tags
    host, repo = registry_ref(image)
    url = f"https://{host}/v2/{repo}/tags/list?n=1000"
    token = None
    tags: list[str] = []
    retries = 0
    for _ in range(1000):  # Immich lists tens of thousands of build tags
        status, headers, body = http_get(url, token)
        if status in (429, 503) and retries < RATE_LIMIT_RETRIES:
            # Rate limited: wait as asked (bounded), then retry the same page.
            retries += 1
            wait = headers.get("Retry-After", "")
            time.sleep(min(int(wait) if wait.isdigit() else 30 * retries, 300))
            continue
        if status == 401 and token is None:
            challenge = bearer_challenge(headers.get("WWW-Authenticate", ""))
            realm = challenge.get("realm", "")
            if not realm.startswith("https://"):
                raise RuntimeError(f"{host} asked for unsupported authentication")
            params = {k: v for k, v in challenge.items() if k in ("service", "scope")}
            params.setdefault("scope", f"repository:{repo}:pull")
            status, _, body = http_get(f"{realm}?{urllib.parse.urlencode(params)}")
            if status != 200:
                raise RuntimeError(f"{host} refused an anonymous token (HTTP {status})")
            data = json.loads(body)
            token = data.get("token") or data.get("access_token")
            continue
        if status != 200:
            raise RuntimeError(f"{host} tag list returned HTTP {status}")
        tags += json.loads(body).get("tags") or []
        link = next_link(headers.get("Link", ""))
        if not link:
            return tags
        url = urllib.parse.urljoin(url, link)
    raise RuntimeError(f"{host} tag list has too many pages")


# --- Backups -----------------------------------------------------------------------------

def mount_source(container: str, destination: str) -> Path:
    mounts = json.loads(docker_inspect("container", container, "{{json .Mounts}}"))
    for mount in mounts:
        if mount.get("Destination") == destination:
            return Path(mount["Source"])
    raise RuntimeError(f"no mount at {destination}")


def backup_files(source: Path, patterns: list[str], dest: Path) -> list[str]:
    dest.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
    # Publish only a complete rollback set. Never remove an existing run on failure.
    with tempfile.TemporaryDirectory(dir=dest.parent) as tmp:
        stage = Path(tmp)
        copied = []
        for pattern in patterns:
            for path in sorted(source.glob(pattern)):
                if path.is_file():
                    target = stage / path.relative_to(source)
                    target.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(path, target)
                    copied.append(str(path.relative_to(source)))
        (stage / "files.json").write_text(json.dumps({"source": str(source), "files": copied}))
        stage.rename(dest)
    return copied


def restore_files(dest: Path) -> None:
    meta = json.loads((dest / "files.json").read_text())
    source = Path(meta["source"])
    for name in meta["files"]:
        shutil.copy2(dest / name, source / name)
    # SQLite journal files that appeared after the backup belong to the new version's database.
    for name in meta["files"]:
        if name.endswith((".db", ".sqlite")):
            for suffix in ("-wal", "-shm"):
                extra = source / f"{name}{suffix}"
                if extra.exists() and f"{name}{suffix}" not in meta["files"]:
                    extra.unlink()


def dir_size(path: Path) -> int:
    return int(run(["du", "-sb", str(path)], check=True).stdout.split()[0])


def snapshot_dir(source: Path, dest: Path) -> None:
    """Copy a stopped app's directory (owners, modes and all) to dest/data."""
    needed = dir_size(source) + FREE_SPACE_MARGIN
    free = shutil.disk_usage(BACKUP_DIR).free
    if free < needed:
        raise RuntimeError(f"not enough space to snapshot {source} ({free >> 20} MiB free, "
                           f"{needed >> 20} MiB needed)")
    dest.mkdir(parents=True, mode=0o700)
    run(["cp", "-a", "--reflink=auto", f"{source}/.", str(dest / "data")], check=True, timeout=3600)
    (dest / "source.json").write_text(json.dumps({"source": str(source)}))


def restore_dir(dest: Path) -> None:
    """Replace the contents of the snapshotted directory (kept, as it may be a mount point)."""
    source = Path(json.loads((dest / "source.json").read_text())["source"])
    for child in source.iterdir():
        if child.is_dir() and not child.is_symlink():
            shutil.rmtree(child)
        else:
            child.unlink()
    run(["cp", "-a", f"{dest / 'data'}/.", f"{source}/"], check=True, timeout=3600)


def prune_backups(service_dir: Path, keep: int = KEEP_BACKUPS) -> None:
    runs = sorted(p for p in service_dir.iterdir() if p.is_dir()) if service_dir.exists() else []
    if service_dir == BACKUP_DIR / "n8n":
        # Interrupted legacy copies must not count toward retained rollback sets.
        runs = [p for p in runs if (p / "files.json").is_file()]
    for old in runs[:-keep]:
        shutil.rmtree(old)


# --- Compose -----------------------------------------------------------------------------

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


def deploy_check(app: dict) -> bool:
    """The deploy script in plan mode: mounts, secrets and Compose config, without starting anything."""
    return run([arg for arg in app["deploy"] if arg != "--apply"]).returncode == 0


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


# --- Update ------------------------------------------------------------------------------

def check_backup_space(source: Path, patterns: list[str]) -> None:
    paths = {p for pattern in patterns for p in source.glob(pattern) if p.is_file()}
    needed = sum(p.stat().st_size for p in paths) + (3 << 30)
    free = shutil.disk_usage(BACKUP_DIR).free
    if free < needed:
        raise RuntimeError(f"backup needs {needed >> 20} MiB including reserve, {free >> 20} MiB free")


def check_service(app: dict, service: str, spec: dict, container: str | None, seen: dict,
                  now: float, chosen: dict[str, str], result: dict) -> dict | None:
    """Pull the service's next image and return an update candidate, or None when current."""
    running_id = docker_inspect("container", container, "{{.Image}}") if container else None
    running_ref = docker_inspect("container", container, "{{.Config.Image}}") if container else ""

    if "track" in spec:  # a moving tag
        pull_image(spec["track"])
        new_id = docker_inspect("image", spec["track"], "{{.Id}}")
        if new_id == running_id:
            return None
        ref = running_ref.split("@")[0]
        old = describe(running_id, ref if ":" in ref.split("/")[-1] else spec["track"])
        new = describe(new_id, spec["track"])
        if "major" in spec and not re.match(rf"^v?{spec['major']}[.]", new):
            result["waiting"].append(f"{service}: review major or unknown release {new}")
            return None
        if old == new:  # a rebuild of the same version
            old, new = f"{old} ({running_id[7:19]})", f"{new} ({new_id[7:19]})"
        return {"service": service, "spec": spec, "container": container,
                "old": old, "new": new, "image": repo_digest(new_id, spec["track"])}

    image = spec["image"]
    current_tag = tag_of(running_ref) if running_ref else None
    if "same_version_as" in spec:
        tag = chosen.get(spec["same_version_as"])
        if tag is None or (container and tag == current_tag):
            return None
    else:
        companions = [s_spec["image"] for s_spec in app["services"].values()
                      if s_spec.get("same_version_as") == service]
        candidate_tags = list_tags(image)
        first_seen = seen.setdefault(image, {})
        reported_waiting = False
        while True:
            tag, waiting = choose_version(
                current_tag, candidate_tags, spec.get("allow", "patch"),
                spec.get("minor_wait_days", 0), first_seen, now,
            )
            if not reported_waiting:
                result["waiting"] += [f"{service} {t}: new minor version, waiting "
                                      f"{spec.get('minor_wait_days', 0)} days after first seen" for t in waiting]
                reported_waiting = True
            if not tag:
                chosen[service] = current_tag
                return None
            refs = [f"{image}:{tag}", *(f"{comp}:{tag}" for comp in companions)]
            missing = [r for r in refs if not manifest_exists(r)]
            if not missing:
                break
            age = now - first_seen.get(tag, now)
            if age < MANIFEST_WAIT_HOURS * 3600:
                result["waiting"].append(
                    f"{service} {tag}: image not yet published in registry, waiting"
                )
                candidate_tags = [t for t in candidate_tags if t != tag]
                continue
            raise RuntimeError(f"image not published after {MANIFEST_WAIT_HOURS}h: {', '.join(missing)}")
    ref = f"{image}:{tag}"
    # VM 140 stores containerd layers and rollback copies on the root filesystem.
    if app["name"] == "n8n" and shutil.disk_usage("/").free < (6 << 30):
        raise RuntimeError("less than 6 GiB free before n8n image pull")
    pull_image(ref)
    if "same_version_as" not in spec:
        chosen[service] = tag
    digest = repo_digest(docker_inspect("image", ref, "{{.Id}}"), ref).split("@", 1)[1]
    return {"service": service, "spec": spec, "container": container,
            "old": current_tag or "not running", "new": tag, "image": f"{ref}@{digest}"}


def update_app(app: dict, stamp: str, dry_run: bool, seen: dict | None = None,
               now: float | None = None) -> dict:
    seen = {} if seen is None else seen
    now = time.time() if now is None else now
    result = {"updated": [], "failed": [], "current": [], "waiting": []}
    override_path = Path(app["compose_dir"]) / "auto-update.yml"
    keep = app.get("keep_backups", KEEP_BACKUPS)
    if not deploy_check(app):
        result["failed"].append(f"{app['name']}: deploy check failed, update skipped (nothing changed)")
        return result

    services = app["services"]
    chosen: dict[str, str] = {}
    blocked: set[str] = set()
    candidates = []
    # Leaders first, so companions know which version to follow.
    for service in sorted(services, key=lambda s: "same_version_as" in services[s]):
        spec = services[service]
        if spec.get("same_version_as") in blocked:
            continue
        container = container_of(app, service)
        if not container and "same_version_as" not in spec:
            result["failed"].append(f"{service}: not running, skipped")
            continue
        try:
            candidate = check_service(app, service, spec, container, seen, now, chosen, result)
        except Exception as exc:  # registry or pull problem: report and leave the service alone
            result["failed"].append(f"{service}: {exc}")
            blocked.add(spec.get("same_version_as", service))
            continue
        if candidate:
            candidates.append(candidate)
        else:
            result["current"].append(service)
    # Images that must match move together or not at all.
    held = [c for c in candidates if c["spec"].get("same_version_as", c["service"]) in blocked]
    for c in held:
        result["failed"].append(f"{c['service']} {c['old']} -> {c['new']}: held back, a companion image failed")
    candidates = [c for c in candidates if c not in held]
    rejected = seen.setdefault("_rejected", {})
    if any(c["image"] in rejected for c in candidates):
        result["failed"].append(f"{app['name']}: paused after rollback, review rejected image")
        return result
    if not candidates or dry_run:
        result["updated"] = [f"{c['service']} {c['old']} -> {c['new']} (dry run)" for c in candidates] if dry_run else []
        return result

    names = [c["service"] for c in candidates]
    watched = [c["service"] for c in candidates if c["container"]]
    snapshots = [(snap["service"], mount_source(container_of(app, snap["service"]) or "", snap["path"]))
                 for snap in app.get("snapshot", [])]
    if snapshots:
        watched = list(services)
    BACKUP_DIR.mkdir(parents=True, exist_ok=True, mode=0o700)
    try:
        for c in candidates:
            if c["spec"].get("backup") and c["container"]:
                source = mount_source(c["container"], c["spec"]["data"])
                if c["service"] == "n8n" and not (source / "database.sqlite").is_file():
                    raise RuntimeError("missing n8n database")
                check_backup_space(source, c["spec"]["backup"])
    except Exception as exc:
        result["failed"].append(f"{app['name']}: backup preflight failed ({exc}), left running")
        return result
    stop = [*app["compose"], "stop"] if snapshots else [*app["compose"], "stop", *watched]
    run(stop, check=True)

    snapshot_root = BACKUP_DIR / "snapshots" / app["name"]
    try:
        for c in candidates:
            if c["spec"].get("backup") and c["container"]:
                c["backup"] = BACKUP_DIR / c["service"] / stamp
                source = mount_source(c["container"], c["spec"]["data"])
                check_backup_space(source, c["spec"]["backup"])
                backup_files(source, c["spec"]["backup"], c["backup"])
        for service, source in snapshots:
            snapshot_dir(source, snapshot_root / stamp / service)
    except Exception as exc:  # nothing has changed yet: start the app as it was
        restarted = run(app["deploy"], timeout=900).returncode == 0 and not wait_healthy(
            app, watched, app.get("health_timeout", HEALTH_TIMEOUT))
        state = "restarted unchanged" if restarted else "RESTART FAILED, app needs attention"
        result["failed"].append(f"{app['name']}: backup before update failed ({exc}); {state}")
        return result

    previous = read_override(override_path) if override_path.exists() else None
    write_override(override_path, with_images(previous or {}, {c["service"]: c["image"] for c in candidates}))
    timeout = app.get("health_timeout", HEALTH_TIMEOUT)
    try:
        deployed = run(app["deploy"], timeout=900).returncode == 0
        unhealthy = wait_healthy(app, watched, timeout) if deployed else watched
    except Exception as exc:
        print(f"deploy or health check failed: {exc}", flush=True)
        unhealthy = watched

    if not unhealthy:
        result["updated"] = [f"{c['service']} {c['old']} -> {c['new']}" for c in candidates]
        for c in candidates:
            if "backup" in c:
                prune_backups(BACKUP_DIR / c["service"], keep)
        prune_backups(snapshot_root, keep)
        run(["docker", "image", "prune", "-f"])
        return result

    # Roll back every service updated in this run: the app's services start together.
    for c in candidates:
        rejected[c["image"]] = stamp
    try:
        run([*app["compose"], "stop"] if snapshots else [*app["compose"], "stop", *names], check=True)
        for c in candidates:
            if "backup" in c:
                restore_files(c["backup"])
        for service, _ in snapshots:
            restore_dir(snapshot_root / stamp / service)
        write_override(override_path, previous)
        rolled_back = run(app["deploy"], timeout=900).returncode == 0 and not wait_healthy(app, watched, timeout)
    except Exception as exc:
        print(f"rollback error: {exc}", flush=True)
        rolled_back = False
    outcome = "rolled back, healthy again" if rolled_back else "ROLLBACK ALSO FAILED, app needs attention"
    for c in candidates:
        reason = "unhealthy" if c["service"] in unhealthy else "updated with an unhealthy service"
        result["failed"].append(f"{c['service']} {c['old']} -> {c['new']}: {reason}; {outcome}")
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--dry-run", action="store_true", help="check and pull only; change nothing")
    parser.add_argument("--config", type=Path, default=CONFIG)
    args = parser.parse_args()

    config = json.loads(args.config.read_text())
    stamp = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    seen = json.loads(SEEN_FILE.read_text()) if SEEN_FILE.exists() else {}
    report = {"finished_at": None, "updated": [], "failed": [], "waiting": []}
    scan = Path("/var/lib/homelab-fleet/scan.json")
    if scan.exists() and time.time() - scan.stat().st_mtime < 36 * 3600:
        findings = json.loads(scan.read_text())["findings"]
        for app in config["apps"]:
            for name, spec in app["services"].items():
                if any(v[0] == "exploited" for v in findings.get(name, {}).values()):
                    leader = spec.get("same_version_as", name)
                    app["services"][leader]["minor_wait_days"] = 0
    for app in config["apps"]:
        try:
            outcome = update_app(app, stamp, args.dry_run, seen)
        except Exception as exc:  # report and move on to the next app
            outcome = {"updated": [], "failed": [f"{app['name']}: {exc}"], "waiting": []}
        report["updated"] += outcome["updated"]
        report["failed"] += outcome["failed"]
        report["waiting"] += outcome.get("waiting", [])

    report["finished_at"] = dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")
    print(json.dumps(report), flush=True)
    if not args.dry_run:
        STATE_DIR.mkdir(mode=0o755, exist_ok=True)
        for path, data in ((SEEN_FILE, seen), (STATE_DIR / "report.json", report)):
            tmp = path.with_suffix(".tmp")
            tmp.write_text(json.dumps(data) + "\n")
            tmp.chmod(0o644)
            tmp.replace(path)
    return 1 if report["failed"] else 0


if __name__ == "__main__":
    sys.exit(main())
