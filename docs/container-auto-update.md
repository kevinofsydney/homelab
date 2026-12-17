# Daily container auto-updates

**Current policy (2026-12-13)** — See [coordinated maintenance](../proxmox/fleet/README.md) for active timers, deployment and rollback.

Owner decisions: 2026-12-10, low-risk apps update weekly with a health check and rollback;
2026-12-11, every app updates automatically, daily, optimised for speed because vulnerabilities
are exploited within days of disclosure. Majors and the databases' own images stay manual.

| App | VM | Follows | Before updating |
| --- | --- | --- | --- |
| Radarr, Sonarr, Prowlarr | media | `linuxserver/<app>:latest` | Copies SQLite databases and `config.xml` |
| Uptime Kuma | home-services | `louislam/uptime-kuma:2-slim` | Copies its SQLite database |
| Paperless-ngx | home-services | `ghcr.io/paperless-ngx/paperless-ngx` versions | Stops the app; copies the PostgreSQL and data directories |
| Immich (server and machine learning together) | immich | `ghcr.io/immich-app/immich-server` versions | Stops the app; copies the PostgreSQL directory |
| n8n (and its relay, same image) | n8n | `docker.io/n8nio/n8n` versions | Copies the SQLite database |

**Version policy** for apps that follow versions (`allow: minor`, `minor_wait_days: 1`):

- A new **patch** (3.3.5 -> 3.3.6) is installed at the next run, within a day of release.
- A new **minor** (3.3 -> 3.4) is installed once the updater has seen it for 1 day, so a broken
  release is usually followed by its fix first. Note that "seen" starts at the updater's first
  run, so releases that already exist at install time also wait 1 day.
- A new **major** is never installed automatically. `update-watch` keeps reporting it; upgrade
  by hand after reading the release notes.
- Only plain `x.y.z` tags count (with or without a leading `v`), never `-rc`, `latest` or build
  tags. n8n publishes pre-release ("beta") versions under plain tags, so the n8n VM follows
  whatever n8n tags next, as the instance already runs the beta line.

Seerr and qBittorrent now use major checks with stopped configuration snapshots. PostgreSQL and Valkey follow the configured major or extension-specific tags. Uptime Kuma uses the slim variant for HTTP and keyword monitors. Browser monitors require a separate review.

## How it works

`fleet@images.timer` (Proxmox, daily 04:30 Sydney)
runs `/usr/local/sbin/homelab-auto-update` (source `scripts/auto-update-images.py`) as root with
`/etc/homelab-auto-update.json` (source `config/auto-update/<vm>.json`). For each app it:

1. runs the deploy script **without** `--apply`. If its checks fail (NAS mount missing, secret
   files or `.env` placeholders), the app is skipped and nothing is stopped;
2. finds the next image: pulls the moving tag, or lists the registry's tags anonymously and
   applies the version policy. Companion images (`same_version_as`) take the leader's version;
   if one of them cannot be pulled, none of the group moves;
3. stops the updated services, or the whole app when it lists `snapshot` directories, and
   copies the state to `/var/backups/homelab-auto-update/` (`<service>/<UTC time>/` for
   files, `snapshots/<app>/<UTC time>/` for directories; `keep_backups` runs are kept, 4 by
   default, 2 for Immich, 3 for Paperless). A snapshot needs its size plus 1 GiB free, or the
   update is skipped and the app restarted unchanged;
4. pins the new image (`repo:tag@sha256:...`) in `<compose dir>/auto-update.yml`, which every
   deploy script layers over the reviewed `compose.yml`, so a reboot keeps it;
5. runs the deploy script and waits for each updated container to report healthy (5 minutes by
   default, `health_timeout` 10 minutes for n8n and Paperless and 15 for Immich, which migrates
   its database on start);
6. on failure, stops the app, restores the copied files and directories and the previous
   `auto-update.yml`, and deploys again.

It writes `/var/lib/homelab-auto-update/report.json` (`updated`, `failed`, `waiting`) and
remembers when it first saw each version in `seen.json` next to it. The Proxmox host's
`update-watch` (daily 09:30) reads the report through the guest agent and adds "auto-updated
..." for a run in the last day and "auto-update FAILED ..." for a rollback in the last week to its
Telegram alert. The VMs need no credentials: the registry tag lists are public.

The repo's `compose.yml` digests (and Paperless's `PAPERLESS_IMAGE` in `.env`) are the
reviewed baseline; `auto-update.yml` on the VM is the running truth. To return to the baseline,
delete `auto-update.yml` and run the deploy script. Bump the baseline in the repo from time to
time so a rebuilt VM does not start far behind.

**What the health check cannot catch:** a release that starts and reports healthy but behaves
differently (an n8n node change, an Immich feature regression). Roll that back by hand (below).

## Operate

- Dry run (checks, lists and pulls only): `sudo homelab-auto-update --dry-run`
- Run now: `sudo systemctl start homelab-auto-update`; logs: `journalctl -u homelab-auto-update`
- Pause: `sudo systemctl disable --now homelab-auto-update.timer`
- Hold one app on its version: remove its app (or service) from `/etc/homelab-auto-update.json`.
- Manual restore of a bad update that passed its health check: stop the app (`docker compose
  ... stop`), copy the newest backup back (`cp -a` from `snapshots/<app>/<time>/<service>/data/.`
  into the emptied directory, or the files from `<service>/<time>/`), delete the service's
  entry from `auto-update.yml`, and run the deploy script.

## Historical standalone installation (do not enable alongside the host timer)

From a checkout of this repository on the operator machine, for `<vm>` = `media`,
`home-services`, `immich` or `n8n`, copy `scripts/auto-update-images.py`,
`config/auto-update/<vm>.json`, `systemd/homelab-auto-update.{service,timer}` and the VM's
updated deploy scripts (`deploy-media.sh`; `deploy-uptime-kuma.sh` and `deploy-paperless.sh`;
`deploy-immich.sh`; `deploy-n8n.sh` to `/opt/homelab/n8n/`) to the VM, then:

```bash
sudo install -o root -g root -m 0700 auto-update-images.py /usr/local/sbin/homelab-auto-update
sudo install -o root -g root -m 0600 <vm>.json /etc/homelab-auto-update.json
sudo install -o root -g root -m 0644 homelab-auto-update.service homelab-auto-update.timer /etc/systemd/system/
sudo systemctl daemon-reload && sudo systemctl enable --now homelab-auto-update.timer
sudo homelab-auto-update --dry-run
```

Enabling the timer where an older weekly timer existed can start a run at once: `Persistent=true`
catches up today's missed 04:30. Registry rate limits (HTTP 429/503) are waited out and retried
up to 5 times, and `docker pull` retries transient errors up to 3 times. Before pulling a
versioned release (and any `same_version_as` companions), the updater checks registry manifests
with `docker manifest inspect`; if a newly published GitHub release does not yet have its container
images pushed, it waits silently up to 24 hours (or falls back to an older published release)
before treating the missing manifest as a failure.

Listing Immich's machine-learning tags takes about a minute and a half (the registry holds over
200,000 build tags); the other apps take seconds.
