# Update alerts

Daily, the Proxmox host checks itself and every running VM for out-of-date critical software and tells the owner on Telegram through the existing alerts bot. It sends nothing when everything is current.

## What it reports

- **Critical packages** pending for 2+ days. That means anything from a `-security` pocket, plus a watchlist: Tailscale, Docker (folded into one entry), OpenSSH, OpenSSL, sudo, systemd, glibc, the QEMU guest agent, the kernel and the Proxmox packages. The two days give the nightly unattended upgrades a chance first, so the alert means they did not install it.
- **A reboot** pending for 3+ days.
- **A new release of a known container app** (n8n, Immich, Paperless-ngx, Uptime Kuma), compared with the image tag that is running. It checks the project's GitHub releases, and counts newer patches of the installed line even when those are pre-releases.
- **A VM it could not read** (guest agent down).

It alerts when that list changes, and repeats an unchanged list weekly. Example:

```
Homelab updates need attention
• n8n (140): Docker 29.9.2→29.10.1, tailscale 1.104.7→1.106.4; reboot needed for 4 days.
• home-services (130): new app release: paperless-ngx 3.3.4 → 3.5.1, uptime-kuma 2.5.8 → 2.5.13.
```

## How it works

- `update-watch.py` runs as root on the host (`update-watch.timer`, 09:30 Australia/Sydney, after the night's guest and host updates).
- **It only reads.** Guests are queried through the QEMU guest agent (`qm guest exec`), which runs `apt list --upgradable`, checks `/var/run/reboot-required` and lists `docker ps` images. No credentials or network access are needed on the guests, and it installs nothing.
- **Messages go out through Proxmox's notification system.** Type `update-watch` uses template `update-watch` (`/etc/pve/notification-templates/default/`). Matcher `update-watch-alerts` sends it to the `telegram-alerts` target. The bot token stays where it already was.
- **State** (when each pending update was first seen, and the last alert) is in `/var/lib/update-watch/state.json`.

## Install (done 2026-12-10)

```bash
install -m 0755 update-watch.py /usr/local/sbin/update-watch
install -d /etc/pve/notification-templates/default
cp update-watch-subject.txt.hbs update-watch-body.txt.hbs /etc/pve/notification-templates/default/
install -m 0644 update-watch.service update-watch.timer /etc/systemd/system/
pvesh create /cluster/notifications/matchers --name update-watch-alerts \
  --match-field exact:type=update-watch --target telegram-alerts \
  --comment 'Out-of-date critical software to Telegram'
systemctl daemon-reload && systemctl enable --now update-watch.timer
```

## Use

- Preview without sending: `update-watch --dry-run`, or with `--no-grace` to ignore the waiting periods.
- Logs: `journalctl -u update-watch.service`.
- To stop: `systemctl disable --now update-watch.timer`, then `pvesh delete /cluster/notifications/matchers/update-watch-alerts`.
- Tests: `python3 test_update_watch.py`.

## Limits

- It doesn't cover the QNAP or the router.
- It doesn't track images pinned only by digest (the linuxserver media apps), or ones it doesn't know.
- Its app list is fixed: add `image → GitHub repo` pairs to `APPS` as stacks are added.
- Unauthenticated GitHub API calls are limited to 60 an hour, far more than the few a day it makes.

It also reads each VM's `/var/lib/homelab-auto-update/report.json` (see [weekly container auto-updates](../../docs/container-auto-update.md)) and adds the images updated in the last day, and any rollback in the last week, to its alert.
