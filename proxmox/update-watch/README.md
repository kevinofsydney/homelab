# Update alerts

**Current policy (2026-12-13)** — See [coordinated maintenance](../fleet/README.md) for active timers, deployment and rollback.

Daily, the Proxmox host checks itself and every running VM for out-of-date critical software and tells the owner on Telegram through the existing alerts bot. It sends nothing when everything is current.

## Current delivery

The host reads the existing target configuration in memory and sends multiline plain text directly through the Telegram Bot API. It checks the acknowledgement before updating delivery state. Backup and exposure matchers are unchanged. No guest receives a bot credential. Use `update-watch --dry-run` or `update-watch --urgent --dry-run`. The urgent path defers while any `fleet@*` oneshot unit is active or activating (`systemctl show -p ActiveState`), alerts immediately only when new urgent items appear (or on the 24-hour reminder or when all urgent items clear), suppresses redundant `<job> job overdue` lines when `fleet@<job>` is already failed, and groups overdue `-security` packages into one alert line per VM after 13 hours (two full 6-hour security cycles). A weekly heartbeat and daily change summaries are separate from urgent reminders. Routine app waits are silent.

## Time-boxed KEV waivers

`KEV_WAIVERS` in `update-watch.py` can suppress an urgent alert for a reviewed, non-exposed container finding while waiting on an upstream stable release. Each waiver matches an exact `(service, id, library, version)` tuple, expires automatically on its `expires` date, and fails closed whenever `require_unexposed` is true unless `docker ps` positively confirms the service has no published host port and is not on the `host` network.

Run `python3 test_update_watch.py` here and the repository test suite from the root.
