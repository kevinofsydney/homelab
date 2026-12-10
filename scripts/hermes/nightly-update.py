#!/usr/bin/env python3
"""Nightly unattended updates for the Hermes VM.

Runs as root from hermes-nightly-update.service. Upgrades Ubuntu packages and Hermes itself,
restarts what needs it, reboots when an update requires it, and writes a summary to
/var/lib/hermes-nightly-update/report.json. A no-agent Hermes job (nightly-update-report.py)
reads that file and messages the owner only about major changes or failures, so updates
still happen when Hermes, its gateway or its model provider is broken.

Never applies an Ubuntu release upgrade: that waits for the owner and a Proxmox snapshot.
"""

from __future__ import annotations

import datetime as dt
import json
import os
import re
import subprocess
import sys
from pathlib import Path

STATE_DIR = Path("/var/lib/hermes-nightly-update")
REPORT = STATE_DIR / "report.json"
REBOOT_MARKER = Path("/var/run/reboot-required")
HERMES_USER = "hermes"
LOCAL_TZ = "Australia/Sydney"
# A run that catches up after the VM was off must not reboot it in the middle of the day.
REBOOT_HOURS = range(0, 7)

MAJOR_EXACT = {
    "libc6", "systemd", "dbus", "python3", "tailscale", "docker-ce", "snapd",
    "qemu-guest-agent", "openssh-server", "sudo",
}
MAJOR_PATTERNS = (re.compile(r"^linux-image-"), re.compile(r"^python3\.\d+$"))
DOCKER_PATTERNS = (re.compile(r"^docker-ce"), re.compile(r"^containerd"))

APT_ENV = {**os.environ, "DEBIAN_FRONTEND": "noninteractive"}
APT_UPGRADE = [
    "apt-get", "-y", "--fix-missing",
    "-o", "DPkg::Lock::Timeout=600",
    "-o", "Dpkg::Options::=--force-confdef",
    "-o", "Dpkg::Options::=--force-confold",
    "full-upgrade",
]


def run(cmd: list[str], env: dict | None = None) -> subprocess.CompletedProcess:
    print("+", " ".join(cmd), flush=True)
    result = subprocess.run(cmd, env=env, capture_output=True, text=True)
    output = (result.stdout + result.stderr).strip()
    if output:
        print(output[-4000:], flush=True)
    return result


def as_hermes(command: str) -> subprocess.CompletedProcess:
    return run(["/usr/sbin/runuser", "-l", HERMES_USER, "-c", command])


def installed_packages() -> dict[str, str]:
    out = subprocess.run(
        ["dpkg-query", "-W", "-f", "${db:Status-Abbrev}\t${Package}\t${Version}\n"],
        capture_output=True, text=True, check=True,
    ).stdout
    return parse_dpkg(out)


def parse_dpkg(text: str) -> dict[str, str]:
    packages = {}
    for line in text.splitlines():
        parts = line.split("\t")
        if len(parts) == 3 and parts[0].startswith("ii"):
            packages[parts[1]] = parts[2]
    return packages


def is_major(name: str) -> bool:
    return name in MAJOR_EXACT or any(p.match(name) for p in MAJOR_PATTERNS)


def package_changes(before: dict[str, str], after: dict[str, str]) -> tuple[list[str], list[str]]:
    """Return (all changed or new package names, readable lines for the major ones)."""
    changed = sorted(n for n, v in after.items() if before.get(n) != v)
    major = []
    for name in changed:
        if not is_major(name):
            continue
        if name in before:
            major.append(f"{name} {before[name]} -> {after[name]}")
        else:
            major.append(f"{name} {after[name]} (new)")
    return changed, major


def hermes_version() -> str:
    result = as_hermes("hermes --version")
    match = re.search(r"v\d+\.\d+\.\d+\S*", result.stdout)
    return match.group(0) if match else "unknown"


def release_available() -> str | None:
    result = run(["do-release-upgrade", "-c"])
    if result.returncode != 0:
        return None
    match = re.search(r"New release '([^']+)' available", result.stdout + result.stderr)
    return match.group(1) if match else "a new release"


def boot_id() -> str:
    return Path("/proc/sys/kernel/random/boot_id").read_text().strip()


def local_hour() -> int:
    result = subprocess.run(["date", "+%H"], env={**os.environ, "TZ": LOCAL_TZ},
                            capture_output=True, text=True)
    return int(result.stdout.strip() or "0")


def upgrade_packages(failures: list[str]) -> None:
    if run(["apt-get", "update", "-qq"], env=APT_ENV).returncode != 0:
        failures.append("apt-get update failed")
    if run(APT_UPGRADE, env=APT_ENV).returncode == 0:
        return
    # A stale mirror index often 404s; refresh and try once more.
    run(["dpkg", "--configure", "-a"], env=APT_ENV)
    run(["apt-get", "update", "-qq"], env=APT_ENV)
    if run(APT_UPGRADE, env=APT_ENV).returncode != 0:
        failures.append("apt-get full-upgrade failed twice")


def update_hermes(failures: list[str]) -> None:
    check = as_hermes("hermes update --check")
    if check.returncode == 0 and "up to date" in (check.stdout + check.stderr).lower():
        return
    # The gateway is restarted below, once, after everything else.
    if as_hermes("hermes update --yes --no-gateway-restart").returncode != 0:
        failures.append("hermes update failed")


def user_systemctl(*args: str) -> subprocess.CompletedProcess:
    return run(["systemctl", "--user", f"--machine={HERMES_USER}@", *args])


def write_report(report: dict) -> None:
    STATE_DIR.mkdir(mode=0o755, exist_ok=True)
    tmp = REPORT.with_suffix(".tmp")
    tmp.write_text(json.dumps(report, indent=2) + "\n")
    tmp.chmod(0o644)
    tmp.replace(REPORT)


def main() -> int:
    failures: list[str] = []
    before_packages = installed_packages()
    before_hermes = hermes_version()
    kernel = os.uname().release

    upgrade_packages(failures)
    update_hermes(failures)

    after_packages = installed_packages()
    after_hermes = hermes_version()
    changed, major = package_changes(before_packages, after_packages)
    hermes_updated = after_hermes != before_hermes and after_hermes != "unknown"

    if any(p.match(n) for n in changed for p in DOCKER_PATTERNS):
        if user_systemctl("restart", "docker.service").returncode != 0:
            failures.append("rootless Docker did not restart after its update")

    reboot = None
    if REBOOT_MARKER.exists():
        reboot = "rebooting" if local_hour() in REBOOT_HOURS else "pending"
    if hermes_updated and reboot != "rebooting":
        if user_systemctl("restart", "hermes-gateway.service").returncode != 0:
            failures.append("the Hermes gateway did not restart after its update")

    report = {
        "finished_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
        "boot_id": boot_id(),
        "kernel": kernel,
        "packages_changed": len(changed),
        "major": major,
        "hermes": {"before": before_hermes, "after": after_hermes},
        "reboot": reboot,
        "release": release_available(),
        "failures": failures,
    }
    write_report(report)
    print(json.dumps(report), flush=True)

    if reboot == "rebooting":
        run(["systemctl", "reboot"])
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
