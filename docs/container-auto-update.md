# Weekly container auto-updates

Owner decision 2026-12-10: low-risk apps update their container images automatically every week,
with a health check and rollback. Riskier apps stay manual and are flagged by the host's daily
`update-watch` alert.

| App | VM | Tracked tag | Why it is automatic |
| --- | --- | --- | --- |
| Radarr, Sonarr, Prowlarr | media | `linuxserver/<app>:latest` | Frequent, routine releases; small SQLite state that is backed up first |
| Uptime Kuma | home-services | `louislam/uptime-kuma:2` | Stays on major version 2; one SQLite database |

Manual on purpose: Immich (breaking releases, server and machine-learning images must match),
PostgreSQL and Valkey (major upgrades need a data migration), n8n (changes can alter workflow
behaviour), Paperless, Seerr and qBittorrent (not yet reviewed for unattended updates; add them
to the VM's config when ready).

## How it works

`homelab-auto-update.timer` (Sundays 04:30 Sydney, up to 15 minutes later, `Persistent=true`)
runs `/usr/local/sbin/homelab-auto-update` (source `scripts/auto-update-images.py`) as root with
`/etc/homelab-auto-update.json` (source `config/auto-update/<vm>.json`). For each service it pulls
the tracked tag. When that tag points at a new image it:

1. stops the service and copies its SQLite databases and config file to
   `/var/backups/homelab-auto-update/<service>/<UTC time>/` (the last 4 are kept);
2. pins the new digest in `<compose dir>/auto-update.yml`, which `deploy-media.sh` and
   `deploy-uptime-kuma.sh` layer over the reviewed `compose.yml`, so a reboot keeps it;
3. runs the deploy script (mount and storage checks included) and waits up to 5 minutes for each
   updated container to report healthy;
4. on failure, stops the updated services, restores the copied files and the previous
   `auto-update.yml`, and deploys again.

It writes `/var/lib/homelab-auto-update/report.json`. The Proxmox host's `update-watch` (daily
09:30) reads that file through the guest agent and adds "auto-updated ..." for a run in the last
day and "auto-update FAILED ..." for a rollback in the last week to its Telegram alert. The VMs
need no credentials to report.

The repo's `compose.yml` digests are the reviewed baseline; `auto-update.yml` on the VM is the
running truth. To return to the baseline, delete `auto-update.yml` and run the deploy script.

## Operate

- Dry run (pulls and compares only): `sudo homelab-auto-update --dry-run`
- Run now: `sudo systemctl start homelab-auto-update`; logs: `journalctl -u homelab-auto-update`
- Pause: `sudo systemctl disable --now homelab-auto-update.timer`
- Manual restore of a bad update that passed its health check: stop the app, copy the files from
  the newest backup folder back into its data directory, delete the service's entry from
  `auto-update.yml`, and run the deploy script.

## Install on a VM

From a checkout of this repository on the operator machine, for `<vm>` = `media` or
`uptime-kuma`, copy `scripts/auto-update-images.py`, `config/auto-update/<vm>.json`,
`systemd/homelab-auto-update.{service,timer}` and the updated deploy script to the VM, then:

```bash
sudo install -o root -g root -m 0700 auto-update-images.py /usr/local/sbin/homelab-auto-update
sudo install -o root -g root -m 0600 <vm>.json /etc/homelab-auto-update.json
sudo install -o root -g root -m 0644 homelab-auto-update.service homelab-auto-update.timer /etc/systemd/system/
sudo systemctl daemon-reload && sudo systemctl enable --now homelab-auto-update.timer
sudo homelab-auto-update --dry-run
```
