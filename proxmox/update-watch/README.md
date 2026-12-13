# Update alerts

**Current policy (2026-12-13)** — See [coordinated maintenance](../fleet/README.md) for active timers, deployment and rollback.

Daily, the Proxmox host checks itself and every running VM for out-of-date critical software and tells the owner on Telegram through the existing alerts bot. It sends nothing when everything is current.

## Current delivery

The host reads the existing target configuration in memory and sends multiline plain text directly through the Telegram Bot API. It checks the acknowledgement before updating delivery state. Backup and exposure matchers are unchanged. No guest receives a bot credential. Use `update-watch --dry-run` or `update-watch --urgent --dry-run`. The urgent path skips normal maintenance interruptions. A weekly heartbeat and daily change summaries are separate from urgent reminders. Routine app waits are silent.

Run `python3 test_update_watch.py` here and the repository test suite from the root.
