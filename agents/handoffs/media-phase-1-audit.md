# Task: Media stack phase 1 — capacity and storage audit

Updated: 2026-12-09
Status: read-only audit complete; measured sizing accepted for the initial workload
Branch: `docs/media-phase-1-audit`

## Scope and decisions

Resume the [media stack plan](../../docs/media-stack.md). The operator requested a phased implementation, stopping for review after each phase. Phase 1 is read-only discovery; do not create guests, change allocation, install packages, change networking or modify NAS or Plex settings.

- Retain the dedicated media guest design, existing Plex service and single NAS export design.
- The operator accepts resource overcommit in principle, subject to measured capacity. Configured guest RAM and vCPU totals alone are not a capacity test. Idle guest RAM is not necessarily reclaimable by the host.
- Start from the existing proposed allocation. Use the media runbook's available-memory planning target and storage guard; do not relax either without a measured justification and review.
- Preserve existing workloads, backup retention and management isolation.

## Live audit evidence — 2026-12-09

Use **2 vCPU, 3 GiB RAM and 30 GiB SSD** initially. The measurements support that allocation for the load observed during the week. The thin-pool guard and NAS layout checks passed. After reviewing the findings, the owner directed implementation to proceed. The audit made no infrastructure changes and triggered no application workloads.

### Proxmox inventory and snapshot

- The Windows operator workstation authenticated to Proxmox with its existing key and the independently verified host pin, using `StrictHostKeyChecking=yes`. This supersedes the earlier execution sandbox socket failure. The checkout was on an unrelated branch, so the audit used an isolated worktree at the verified draft PR head. Consolidated site inventory was absent and service-specific inventory and local SSH pins were present.
- Proxmox VE 9.3.1 reported an i5-12500T with 6 cores and 12 threads. The cluster inventory showed the five running guests below and stopped template 9000, with no containers. The cluster's next-ID check confirmed 150 was available at inspection time. All five running guests had `onboot=1`.

| VM | Workload | vCPU | Configured RAM | Virtual disk |
| --- | --- | ---: | ---: | ---: |
| 100 | Development | 4 | 8 GiB | 100 GiB |
| 101 | Hermes | 4 | 8 GiB | 80 GiB |
| 120 | Immich | 4 | 8 GiB | 80 GiB |
| 130 | Paperless and Uptime Kuma | 2 | 4 GiB | 60 GiB |
| 140 | n8n | 2 | 3 GiB | 40 GiB |

- The guests total 31 GiB configured. The proposed guest would bring this to 34 GiB. Each running guest reported its balloon at the configured maximum, with a virtio balloon device and no configured lower minimum. The installed Proxmox auto-ballooning code skips guests without that minimum. Budget zero automatic balloon reclaim from the existing guests.
- The host saw 31.0 GiB of RAM with 10.75 GiB available, compared with about 10 GiB in the earlier owner snapshot. The host used 32 KiB of 8 GiB swap. The short `vmstat` sample showed zero swap-in and swap-out, with 97–100% CPU idle. Memory pressure was zero across the 10-, 60- and 300-second windows. I/O pressure was 0.04%, 0.02% and 0.00% across those windows.
- The non-rotational disk was 476.9 GiB as reported by the OS. The root filesystem had about 77 GiB available. The active 347.90 GiB thin pool was 44.06% data used and 1.87% metadata used. Applying the clone script's `pvesm status` guard to the full 30 GiB requested leaves 164.61 GiB free (47.32%), above the 20% requirement.

### Proxmox Week history

Reviewed the node's Week RRD `AVERAGE` and `MAX` series and the five guests' Week `AVERAGE` series. The data use 30-minute bins. The host had 334 completed average bins with data, spanning roughly seven days through 9 December. Excluded the newest bin from each series to avoid counting a partial interval.

| Host metric | Observation |
| --- | --- |
| Available RAM | Lowest Week bin average 11.00 GiB, median 11.57 GiB. A follow-up Day query found a lowest average of 11.02 GiB across 1,439 completed one-minute bins. No observed bin average fell below 7 GiB. The API offers average and maximum consolidation, so a short-lived drop below the target could go unobserved. |
| CPU | Median bin average 0.79%, highest bin average 9.47%, highest recorded `MAX` 23.63%. |
| Swap and memory pressure | Swap usage peaked at 32 KiB. Recorded memory pressure was zero in both series. The Week data report swap occupancy. Swap traffic was checked separately in the live sample. |
| I/O | Peak I/O wait was 2.77% in the average series and 8.21% in the maximum series. I/O full pressure reached 13.26% and 47.13% respectively. The highest-average I/O wait bin also contained a successful 16-minute VM backup. This establishes overlap in time. The data cannot isolate how much of the I/O pressure came from the backup. |

All five guests had telemetry in the lowest-available-memory bin. Guest CPU averages in that bin ranged from 0.65% to 1.92%. Immich had about 7.77 GiB host-resident memory and the highest individual guest CPU bin average during the week (20.46% of its assigned CPU). Paperless and Uptime Kuma had about 3.73 GiB host-resident memory in the low-memory bin. Development, Hermes and n8n also showed resident memory and some disk activity, with individual weekly CPU bin averages peaking below 1.81% each. The history establishes coexistence under observed load. It cannot identify a simultaneous Immich processing batch, Paperless OCR queue, Hermes job, active development session and migrated n8n execution from resource telemetry alone.

The n8n VM and Docker were running. A read-only Docker inventory found zero n8n Compose service containers, including stopped containers. The private HTTPS health endpoint returned HTTP 502 with a valid certificate, and a request to the guest's loopback health endpoint through pinned SSH received connection refused. The app could supply no representative execution during the sample. Workflow migration remains unverified. [n8n deployment evidence](../../compose/n8n/README.md#deployment-evidence)

At the lowest observed average, a fully used 3 GiB guest would leave roughly 8 GiB before additional host overhead. Keep the existing 7 GiB pre-addition guideline and continue comparing naturally occurring workload windows with host available memory, swap activity and pressure. The audit supports retaining the existing guests and hardware.

### NAS and Plex

- The operator workstation authenticated to the NAS over its LAN SSH route using a second existing operator key and the saved host pin with `StrictHostKeyChecking=yes`. QTS reported version 5.2.11. The documented private QTS HTTPS route also returned a valid certificate.
- The movie and TV library dialogs each showed one configured folder and were closed without saving. A read-only Plex metadata query on the NAS confirmed both configured roots exist, are under the existing media share and have the same filesystem device as the volume root.
- NAS-side filesystem inspection measured **7.75 TiB total and 4.15 TiB available** on the target ext4 volume. The active Proxmox backup export was independently mapped to the same filesystem by device number, so backup and media growth draw from that same free space.
- Proxmox's `showmount -e` query advertised three exports, each limited to one IPv4 client. The NAS active NFS table showed six ordinary read/write entries, each restricted to a single IPv4 client. Four applied root squash and two disabled it. The NFSv4 pseudoroot was separately advertised as read-only for any client with no root squash. Preserve the current exports. Use a single-client rule with root squash for the new share.
- A separate shared folder at the target volume root can hold both downloads and media under one export, alongside the existing media share. The Plex roots can stay in place. Provisioning still needs to verify the final mount, service identities, permissions and hardlinks before adding the new library folders.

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

- [x] Current host identity, VM inventory and running state independently verified. VM ID 150 was available.
- [x] Current and historical host utilisation reviewed, including available RAM, swap occupancy and memory pressure. Live swap activity was sampled separately.
- [x] Initial sizing evaluated against observed overlap and the 7 GiB planning target. Full overlap with a migrated n8n workload remains unobserved and the sizing decision is limited to the current deployment.
- [x] Physical storage and thin-pool data/metadata usage verified against the existing 20 percent storage guard.
- [x] NAS identity, target-volume free space, existing export rules and same-filesystem placement verified through authenticated management. Existing Plex folder mappings were preserved.
- [x] Capacity recommendation, discrepancies and unmeasured workloads recorded.
- [x] Stayed within the read-only Phase 1 boundary.

## Validation and privacy

Live evidence comes from strict SSH, Proxmox inventory, configuration and RRD APIs, host resource commands, mountd and the NAS active export table, NAS mount and filesystem inspection, a read-only Plex metadata query, and the existing Plex session. Store any raw diagnostics, exact addresses, device identifiers, share names, keys and credentials only in ignored local inventory or the operator's secure storage. No new secrets were created or need to be retained.

## Remaining work

Recheck available memory immediately before starting the media VM and compare pressure, swap activity and available memory after startup. The Day series had a lowest 11.02 GiB average across 1,439 completed one-minute bins. That evidence and the Week history support a staged start at the proposed size. The representative migrated n8n load remains unmeasured. Reassess headroom as that workload is introduced. The owner has directed the media implementation to proceed through the remaining phases.

## Coordination and approval

Follow [agent operating rules](../../AGENTS.md) for review, CI and merge. The operator authorised read-only Phase 1 and accepts measured overcommit in principle. Any changes to running infrastructure require separate approval. This handoff does not grant credentials or management access.
