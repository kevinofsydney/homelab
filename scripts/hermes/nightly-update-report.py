#!/usr/bin/env python3
"""Turn the nightly update report into a short message for the owner.

Runs as a no-agent Hermes cron job (`hermes cron create ... --script nightly-update-report.py
--no-agent`), installed as ~/.hermes/scripts/nightly-update-report.py. Hermes delivers stdout
verbatim; empty stdout sends nothing. Reads the report that hermes-nightly-update.service
writes as root and says something only when a major package, Hermes, the kernel or the
Ubuntu release changed, a reboot happened or is due, or something failed. Also says so when
the update has not run for over a day.
"""

from __future__ import annotations

import datetime as dt
import json
import os
import sys
from pathlib import Path

REPORT = Path("/var/lib/hermes-nightly-update/report.json")
SEEN = Path.home() / ".hermes" / "nightly-update-report.seen"
STALE_AFTER = dt.timedelta(hours=26)
UNIT_HINT = "Check with: systemctl status hermes-nightly-update"


def current_boot_id() -> str:
    return Path("/proc/sys/kernel/random/boot_id").read_text().strip()


def current_kernel() -> str:
    return os.uname().release


def compose(report: dict | None, now: dt.datetime, seen: str, boot_id: str, kernel: str) -> tuple[str, str]:
    """Return (message, new seen marker). An empty message means stay quiet."""
    if report is None:
        marker = "missing"
        if seen == marker:
            return "", marker
        return f"Hermes VM nightly update: no report found. {UNIT_HINT}", marker

    finished = dt.datetime.fromisoformat(report["finished_at"])
    if now - finished > STALE_AFTER:
        marker = f"stale:{report['finished_at']}"
        if seen == marker:
            return "", marker
        when = finished.strftime("%Y-%m-%d %H:%M UTC")
        return f"Hermes VM nightly update has not run since {when}. {UNIT_HINT}", marker

    marker = report["finished_at"]
    if seen == marker:
        return "", marker

    lines = []
    hermes = report.get("hermes", {})
    if hermes.get("before") != hermes.get("after"):
        lines.append(f"- Hermes {hermes.get('before')} -> {hermes.get('after')}")
    lines += [f"- {item}" for item in report.get("major", [])]

    reboot = report.get("reboot")
    if reboot == "rebooting":
        if boot_id != report.get("boot_id"):
            lines.append(f"- Rebooted; back online on kernel {kernel}")
        else:
            lines.append("- A reboot was started but the VM has not restarted")
    elif reboot == "pending":
        lines.append("- A reboot is needed; it will happen in the next nightly run")
    elif lines and hermes.get("before") != hermes.get("after"):
        lines.append("- Hermes restarted and is back online")

    if report.get("release"):
        lines.append(f"- Ubuntu {report['release']} is available (not installed; take a snapshot first)")
    for failure in report.get("failures", []):
        lines.append(f"- FAILED: {failure}. {UNIT_HINT}")

    if not lines:
        return "", marker
    count = report.get("packages_changed", 0)
    header = f"Hermes VM nightly update ({count} package{'s' if count != 1 else ''} changed)"
    return "\n".join([header, *lines]), marker


def main() -> int:
    try:
        report = json.loads(REPORT.read_text())
    except FileNotFoundError:
        report = None
    seen = SEEN.read_text().strip() if SEEN.exists() else ""
    now = dt.datetime.now(dt.timezone.utc)
    message, marker = compose(report, now, seen, current_boot_id(), current_kernel())
    SEEN.write_text(marker + "\n")
    if message:
        print(message)
    return 0


if __name__ == "__main__":
    sys.exit(main())
