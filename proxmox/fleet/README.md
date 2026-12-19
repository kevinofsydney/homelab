# Coordinated guest maintenance

Deployed policy for the six Ubuntu guests. Proxmox keeps its own 03:30 guarded job. This supersedes the early two-guest policy in docs/maintenance.md and the independent image timers. All times are Australia/Sydney. No new guest access keys are required.

| Time | Job |
| --- | --- |
| 00:35, 06:35, 12:35, 18:35 | Refresh indexes and run unattended-upgrade. Keep native Ubuntu timers as fallback. |
| 01:00 | Guest Ubuntu updates including the updates pocket and Tailscale. Hermes already has its own 02:00 package job. |
| 01:20 and every six hours thereafter | Correlate the latest ten Ubuntu notices with installed binary versions and CISA KEV. This supplements the full APT security feed. |
| 04:30 | Run the existing guest image services in sequence after checking VM backups. |
| 05:30 | Docker packages and conditional guest reboots. No scheduled reboot starts outside 05:00–06:59. |
| 07:30 | Verify guest-agent access, SSH, Tailscale, dpkg, expected containers, deploy preflights and the n8n endpoint. |
| 08:00 | Scan running images on the four Compose guests. |
| 09:30 | Send a changed daily Telegram digest and weekly heartbeat. Check urgent exceptions every 15 minutes. |

## Controls and limitations

As of 19 December, while the trial state file exists and VM 160 runs, the coordinator checks host MemAvailable before each image scan. Below 3 GiB (trial floor plus scanner allowance), it reports the scan as failed and leaves it for retry. Check the scan journal and rerun the affected scan after pressure clears. This cannot prevent memory growth from other workloads. Restore the saved pre-recovery coordinator to reverse this change.

The host uses the backup lock during package and app work. It defers on contention, reports failure and retries on the next schedule. Ordinary changes require the configured NFS source and an archive less than 96 hours old per guest. The security pass can proceed independently of backup availability, and retries transient `apt-get update` / `unattended-upgrade` mirror failures up to three times unless `dpkg --audit` reports an interrupted transaction. The guest uses APT simulation, trusted candidate origins, normal phasing, exact versions, no removals and preserved conffiles. Upgrades to a new Docker component major stop for review. An OS or Docker failure stops the sequence. Security, scans and health continue on the other machines and fail the job at the end. A failed engine upgrade can require restoring a VM. It does not trigger a blind downgrade.

On boot the guest must change boot ID, clear its reboot flag and pass the preflight. The host limits another reboot attempt for 20 hours. The current inventory is established during installation from healthy running containers. Review /var/lib/homelab-fleet/expected after intentional changes. The guest agent must be able to run systemd jobs. The service log on the VM is fleet-<invocation>. A timer on this host cannot report a complete host or network outage.

Trivy runs from a digest-pinned scanner container. A networked step caches vulnerability databases, then offline scans mount local image archives read-only without a Docker socket. The scanner uses vendor and language advisories, including GitHub advisory data. CISA matches include issues with no available fix. Other high and critical findings require a reported fixed dependency version, which may not yet be shipped by the application. A package match does not establish exploitability. Custom images are scanned but require their source projects to publish fixes. A current KEV match can bypass the minor wait for the affected versioned service at its next run. Distribution, incompatible component and schema migrations remain operator decisions. No guaranteed remediation time applies to upstream fixes.

## Installation and recovery

Stage fleet/*.py and lock.conf from this directory, scripts/auto-update-images.py, config/auto-update/*.json and proxmox/update-watch/update-watch.py flat in a root-only directory on the host. Compare deployed files first. Run the following only with deployment approval and a verified matching inventory.

1. Run `python3 install-guests.py` then `python3 fleet.py health`. Check each baseline against the intended stacks. Guest replacements retain the first .before-fleet copy.
2. For isolated PostgreSQL recovery checks on each database guest, run `qm guest exec <vmid> --pass-stdin 1 --timeout 240 -- python3 - < restore-test.py`. This takes a physical backup, simulates damage in temporary storage, restores the copy and checks the table count on an isolated container. Check disk headroom first.
3. Run `python3 fleet.py <mode>` for security, os, images, docker, health and scan. Manual all combines OS and Docker, including Hermes. Manual activate only checks reboot need. Both can reboot outside the schedule and require an approved window. Run `python3 advisories.py` and inspect the reports.
4. Run `python3 install-host.py` to enable the timers and retire duplicate guest image timers. Check `systemctl list-timers 'fleet*'`, `journalctl -u 'fleet*'` and `update-watch --dry-run`. Run `systemctl start update-watch` for a real digest.
5. Inspect /var/lib/homelab-fleet/scan.json on the affected guest and notices.json on the host. Inspect the per-guest auto-update report and seen.json. The _rejected mapping holds failed image digests. Review and remove only the intended entry before retrying a rejected image. Use the application recovery instructions in docs/container-auto-update.md.
6. To pause, disable the relevant fleet@<mode>.timer on the host. Let active transactions finish. To revert, disable the fleet timers, restore the prior update-watch and guest files, remove the fleet drop-ins, reload systemd and re-enable homelab-auto-update.timer on each app guest. Check for catch-up runs. This does not downgrade installed packages or migrated databases.
