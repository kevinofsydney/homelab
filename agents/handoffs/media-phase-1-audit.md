# Task: Media stack phase 1 — capacity and storage audit

Updated: 2026-12-09
Status: partial live audit; Phase 1 acceptance pending
Branch: `docs/media-phase-1-audit`

## Scope and decisions

Resume the [media stack plan](../../docs/media-stack.md). The operator requested a phased implementation, stopping for review after each phase. Phase 1 is read-only discovery; do not create guests, change allocation, install packages, change networking or modify NAS or Plex settings.

- Retain the dedicated media guest design, existing Plex service and single NAS export design.
- The operator accepts resource overcommit in principle, subject to measured capacity. Configured guest RAM and vCPU totals alone are not a capacity test. Idle guest RAM is not necessarily reclaimable by the host.
- Start from the existing proposed allocation. Use the media runbook's available-memory planning target and storage guard; do not relax either without a measured justification and review.
- Preserve existing workloads, backup retention and management isolation.

## Work completed

Repository review: the media design, application guest provisioning pattern, storage gates and staged automation workload were reviewed. The media Compose definition was not present on the reviewed default branch. Live inventory, current utilisation, SSH access and available NAS capacity are not verified by this review. No infrastructure was changed.

## Live audit evidence — 2026-12-09

**Phase 1 partially verified.** The media guest remains proposed at 2 vCPU, 3 GiB RAM and 30 GiB of thin-provisioned SSD. The audit produced no basis for approving placement, changing existing allocations or departing from the 7 GiB headroom guideline.

| Check | Observation |
| --- | --- |
| Operator workstation and inventory | Confirmed operation from the Windows operator workstation. The checkout was clean on an unrelated branch. The consolidated ignored site configuration and application inventory were absent. Existing service-specific inventory and SSH host pins were present. |
| Proxmox access | Strict SSH to the last documented management address failed before negotiation. The workstation execution sandbox denied outbound sockets. The browser reached the HTTPS endpoint but rejected its certificate chain, so no login or independent host-key verification took place. |
| QNAP access | QTS reached its sign-in page over the documented private HTTPS route using the workstation's existing name mapping. QTS authentication and QNAP SSH identity verification are outstanding. |
| Existing Plex | The LAN Plex web app opened under the existing account. The movie and TV library folder dialogs each showed one configured absolute NAS path. Both dialogs were closed without saving. The library paths do not establish NAS free space, export permissions or whether a future downloads and media layout can share a filesystem. |
| Host metrics and storage | VM inventory and ID availability, actual RAM and reclaimability, swap, pressure, CPU and I/O history, thin-pool data and metadata, and NAS capacity and exports remain unmeasured. |
| n8n | The [deployment evidence](../../compose/n8n/README.md#deployment-evidence) supersedes the older source-only summary. The dedicated VM was created, staged, enrolled on the private network and added to VM backups. Current running state and representative workflow load still require live verification. |

Resume from an operator session that can reach the hosts. Verify both SSH fingerprints against the trusted console or existing independently verified records. Use the trusted Proxmox CA or local console, and sign in to QTS with the existing account. Collect the host snapshot and Week view plus representative overlap evidence, then the NAS volume and export evidence. Leave the proposed allocation conditional until those measurements support it. No new secrets were created or need to be retained.

## Read-only audit procedure

Use the [operator access runbook](../../docs/operator-access.md) and private site inventory from a trusted management session. Verify SSH host identity; do not disable host-key checks or copy operator credentials to a worker.

On the verified Proxmox node:

```bash
uptime
qm list
pct list
free -h
vmstat -w 1 6
swapon --show
cat /proc/pressure/memory
cat /proc/pressure/cpu
cat /proc/pressure/io
df -h /
pvesm status
lvs -S 'segtype=thin-pool' -o lv_name,lv_size,data_percent,metadata_percent
```

Inspect guest RAM/ballooning settings and current running state with the Proxmox UI or `qm config` for each inventoried VM. Compare the node's Week view for RAM, CPU, I/O and swap against the instantaneous snapshot. Where possible, collect another snapshot during representative concurrent workloads (photo processing, document OCR, automation and coding). Record whether all intended always-on guests are actually running; a stopped or staged workload must not be mistaken for a permanent saving.

In QNAP Storage & Snapshots and the existing Plex configuration, inspect volume free space, existing library paths, export permissions and whether the intended downloads and media directories can reside on one filesystem. Do not create a share or change a library. Keep raw outputs in ignored local storage, not Git.

## Phase 1 acceptance

- [ ] Current host identity, VM inventory and running state independently verified.
- [ ] Current and historical host utilisation reviewed, including available RAM, swap activity and memory pressure.
- [ ] Expected headroom during overlapping workloads established; apply the media runbook's initial planning target (at least 7 GiB available at normal peaks before adding a 3 GiB guest).
- [ ] Physical storage and thin-pool data/metadata usage verified against the existing 20 percent storage guard.
- [ ] NAS space, intended storage layout and existing Plex library compatibility verified.
- [ ] Capacity recommendation and any discrepancies recorded; identify any unmeasured workload explicitly.
- [x] Stopped the partial audit without deployment or allocation changes.

## Validation and privacy

The dated observations above are the verified subset. Leave Phase 1 open until the host and storage gates have evidence. Record a sanitised conclusion here; store raw host output, exact addresses, device identifiers, share names, keys and credentials only in ignored local inventory or the operator's secure storage. Never commit raw diagnostic output or screenshots.

## Remaining work

Resume the host and NAS checks from an authorised management session, record the measured results privately, summarise capacity conclusions without site values, and review the phase gate. If results are insufficient, defer provisioning rather than treating an idle snapshot as a guarantee. Phase 2 is the source implementation PR described in the canonical media runbook; it is not part of this audit.

## Coordination and approval

Follow [agent operating rules](../../AGENTS.md) for review, CI and merge. The operator authorised read-only Phase 1 and accepts measured overcommit in principle. Any changes to running infrastructure require separate approval. This handoff does not grant credentials or management access.
