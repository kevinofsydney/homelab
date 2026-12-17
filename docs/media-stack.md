# Plex media requests and automation

**Status (2026-12-10) — owner access and reboot recovery verified.** VM 150 runs the [Compose stack](../compose/media/README.md) on the verified QNAP export. Seerr is linked to Plex and both media managers and is served privately to the owner through the Tailnet. The VM is on the existing backup schedule. Pending: admin logins for Radarr, Sonarr and Prowlarr, approved sources, automatic search, household access and a media VM restore test. Follow the [owner setup checklist](../compose/media/README.md#owner-setup-checklist). See the [provisioning and startup handoff](../agents/handoffs/media-vm-stage.md).

**Phase 1 audit (2026-12-09).** Proxmox's observed Week load and thin-pool guard support the initial sizing. The n8n VM's future workflow load remains unmeasured. VM ID 150 was available when checked. The QNAP audit verified the target ext4 volume, current export restrictions and existing Plex folders. The target volume had 4.15 TiB available, shared with the backup export. A separate shared folder on that filesystem can host both downloads and media. See the [audit evidence](../agents/handoffs/media-phase-1-audit.md).

The clone helper passed in plan mode with the existing template, active thin storage and proposed guest size. This verified the clone prerequisites without writing to Proxmox.

## Design

1. The household requester opens Seerr through private Tailscale HTTPS, signs in with a Plex account that has access to the server, and requests a movie or specific TV seasons. Grant request and auto-approval permissions to that account. Seerr syncs the Plex library to show existing availability.
2. Seerr sends the approved movie to Radarr or the series to Sonarr. Enable automatic search in the default service integrations. Prowlarr syncs indexers into both apps. The selected release must match the configured quality and availability profile.
3. Use one download client initially. Choose qBittorrent for torrents or SABnzbd for Usenet after the owner confirms which sources they use. Only configure sources the owner is authorized to use. The downloader writes to QNAP, Sonarr or Radarr imports the result, and the existing Plex server on QNAP scans and plays it.

| Component | Placement and access |
| --- | --- |
| Seerr | Dell VM, loopback HTTP behind Tailscale Serve HTTPS. Requester and operator have their own identities. Seerr reaches Plex and both *arr APIs. |
| Sonarr and Radarr | Dell VM, shared Docker network, owner-only admin access, read/write access to downloads and media. |
| Prowlarr | Dell VM, shared Docker network, owner-only admin access. |
| One downloader | Dell VM, shared Docker network, owner-only admin access, write access to downloads. |
| Plex | Existing QNAP instance, with the new TV and movie folders added to the corresponding libraries after testing. |

See [Seerr service setup](https://docs.seerr.dev/using-seerr/settings/services/), [Servarr container paths](https://wiki.servarr.com/docker-guide) and [Plex library folders](https://support.plex.tv/articles/200288896-creating-libraries/).

## 1. Check access and capacity

- Use the [operator access runbook](operator-access.md). From Framework on 2026-12-03 the dev guest matched a saved host key and recognized the operator's key. Interactive authentication needs the local private-key passphrase. The isolated dev guest cannot reach Proxmox management. The physical host was unreachable on TCP 22 and 8006. QNAP HTTPS and SSH were reachable over Tailscale, but the offered SSH host keys did not match Framework's saved keys. The ignored site inventory was absent from that checkout.
- Use a trusted home-LAN management session or the Dell console to collect host metrics. For remote access, a candidate is an approved Tailscale subnet route to the verified Proxmox management IP only (`/32`). Confirm the router can reach the host and validate its identity. Scope TCP 22 and 8006 to the operator, review any broader grants, and test both permitted and denied access. If needed, add a replacement Framework public key through a trusted Proxmox admin session.
- Review the current snapshot and the node's Week view against naturally occurring n8n, Immich, OCR, Hermes and development activity. Record finer-resolution evidence if 30-minute consolidation obscures short troughs in available RAM. Check QNAP's target data-volume free space in Storage & Snapshots and account for both incomplete downloads and retained media.

```bash
free -h
vmstat -w 1 6
df -h /
pvesm status
lvs -S 'segtype=thin-pool' -o lv_name,lv_size,data_percent,metadata_percent
```

Start with **2 vCPUs, 3 GiB RAM and a 30 GiB virtual SSD** for a dedicated Ubuntu guest. Consider 4 GiB if measured SABnzbd repair or unpack peaks require it. The existing guests have 31 GiB configured, including the staged 3 GiB n8n guest. The additional VM brings that to 34 GiB configured on the 32 GB host. Actual usage, fixed memory settings, peak overlap and host overhead determine whether it fits. An initial planning target is at least 7 GiB available at normal peaks before adding the 3 GiB guest, leaving about 4 GiB of margin. Use the clone script's 20 percent storage guard.

Measure before resizing. If memory is tight, review running the 8 GiB development VM on demand or sizing it to 6 GiB after a representative session. Keep n8n at 3 GiB through initial migration and assess other workloads from measured peaks. Defer hardware purchases until those measurements show a need. See the separate [n8n migration runbook](../compose/n8n/README.md#deployment-evidence) for its staged status.

## 2. Prepare the source PR

1. Confirm the downloader, indexers, expected maximum release size and the initial movie and TV quality profiles. Keep account values and API keys in ignored configuration or a secret store.
2. Review the [prepared media source](../compose/media/README.md) against the [Compose contract](../compose/README.md). It pins amd64 images by digest, puts application databases and configuration on local SSD, and uses non-root service identities. The mount-gated systemd unit uses the same exact-source mount check as Immich.
3. Define a private Docker bridge so Seerr, Prowlarr, Sonarr, Radarr and the downloader can call each other by service name. Allow the outbound access each service needs. Publish Seerr and any admin UI needed for SSH forwarding to loopback only. Include health checks and disable Docker restart policies that would bypass the mount gate. Render Compose, run source validation, and review the deployment PR before applying it.

## 3. Provision the guest and storage

1. Following approval, set the clone script's verified node, storage, bridge, template, unused guest ID and name, and host-local approved public-key file. From the Proxmox host run the plan first:

   ```bash
   APP_VM_CORES=2 APP_VM_MEMORY_MIB=3072 APP_VM_DISK_GIB=30 \
     bash scripts/clone-application-vm.sh
   ```

   Review the plan before repeating with `--apply`. The helper leaves the guest stopped. Render the [media firewall template](../proxmox/firewall/media.fw.example) from privately verified site values and apply it before boot. Set up a stable LAN address and apply the reviewed baseline and Docker roles. Pin the guest SSH key through the trusted Proxmox management path before remote login. Enrol the guest in Tailscale as a private service. Permit QNAP NFS and the Plex web endpoint it needs, plus reviewed DNS and external destinations. Keep Proxmox and QTS management routes blocked from the media guest.
2. Following approval, create a dedicated QNAP NFS export on the existing data volume. Restrict it to the media guest's LAN IP, with root squash and verified numeric UID/GID permissions. On the guest mount one export at the chosen `MEDIA_NAS_ROOT`. Confirm the exact source before creating any directories. Keep actual addresses and export values in ignored configuration:

   ```bash
   bash scripts/check-mount.sh "$MEDIA_NAS_ROOT" "$MEDIA_NAS_SOURCE"
   ```

3. On the verified mount create `downloads/`, `media/movies/`, and `media/tv/`. Mount the export as `/data` in Sonarr and Radarr. Give the downloader only its download subtree at the same `/data/downloads` path. The managers need to see downloads and their destination on one mount to support torrent hardlinks. Seerr and Prowlarr need no media mount. Test permissions as the service identities and, for torrents, verify a disposable import shares the same inode. Confirm the Plex process can read the library folders on QNAP.
4. Configure systemd to start the stack after the exact NFS mount is verified, following [storage guidance](storage.md). Set `create_host_path: false` on bind mounts. Avoid starting Compose directly, which would skip the source check. Use the wrapper's plan mode to verify the mount identity, directories, service identities and rendered Compose before approved startup.

## 4. Configure and verify the request flow

1. Start the stack via the approved wrapper and confirm the containers are healthy. Use owner-only SSH forwarding for administrative web setup. In Prowlarr, add the selected indexers and sync them to Sonarr and Radarr. Configure the downloader categories for TV and movies. In Sonarr and Radarr, set the respective root folders to `/data/media/tv` and `/data/media/movies`, set profiles, and confirm completed-download handling sees the same paths.
2. Connect Seerr to the existing Plex server and sync its libraries. Add the default Sonarr and Radarr integrations using internal Docker names, the correct root folders and quality profiles, and enable automatic search. Import or enable Plex sign-in for the requester and grant request plus auto-approval permissions. Plex Watchlist auto-request is optional after the website works.
3. With approval, use [Tailscale Serve](https://tailscale.com/docs/features/tailscale-serve) to proxy private HTTPS to Seerr's loopback port. Grant the requester's own Tailscale identity only the Seerr HTTPS port. The admin interfaces stay loopback-bound in the guest. On 2026-12-17 the owner approved publishing them to the Tailnet through Serve as well; see [admin access](../compose/media/README.md#admin-access). From the requester's phone off Wi-Fi, confirm Seerr works, and verify that the media VM's SSH and admin UIs and infrastructure management endpoints remain inaccessible to that identity.
4. Use authorized test media for one movie and one TV request. Observe auto-approval, job selection, download completion and import. With approval, add the new folders to the corresponding existing Plex libraries, preserving their current paths. Scan, confirm playback from the requester's Plex account, and confirm Seerr shows the titles as available.
5. Test guest reboot recovery and a controlled missing-mount start with the new stack stopped. The wrapper must refuse startup with the wrong or unavailable export, and the local mountpoint must not receive data. Check actual host RAM, SSD, CPU and I/O during an import and an n8n workflow. Record versions, test outcomes and remaining gaps in [shared context](../agents/context.md).

## 5. Backups, rollback and stretch goal

- After approval, include the media guest in the existing Proxmox backup job without changing retention. Take a consistent app-state backup before upgrades and test recovery into an isolated guest. VM backups cover SSD app state. The NFS library and downloads require a separate NAS backup decision.
- To roll back, disable the media startup unit and private request route, stop its containers, then remove only the newly added Plex library paths if necessary. Preserve NAS files and the pre-existing Plex folders. Keep app state and the export for diagnosis. For an upgrade rollback after a database migration, restore the pre-upgrade state with the previous image digests.
- **Stretch goal — browser-only Seerr access.** If the household requests access without the Tailscale client, evaluate Cloudflare Tunnel and Access for Seerr alone, keeping Plex sign-in. Follow [public ingress acceptance](bot-protection.md), use the cf CLI under the repository rules, and obtain separate approval before publishing.

## Plex away from home over Tailscale

Plex Remote Access stays off (decided 2026-12-10, see the [exposure audit](exposure-audit.md)), so no Plex port is open to the internet. Away from home, Plex is played over Tailscale. The playing device needs Tailscale connected.

1. In Plex Web, open **Settings → Network** (show advanced settings).
2. **Custom server access URLs:** `http://<NAS Tailscale IP>:32400`. Take the address from `tailscale status`, and do not write it into this repository. This tells Plex apps where to find the server when the LAN address is unreachable.
3. **LAN Networks:** the home subnet and `100.64.0.0/10`, comma-separated. Plex then treats tailnet clients as local, so it applies no remote bitrate limits and does not route through the Plex relay.
4. Save, then test from a phone on mobile data with Tailscale on. The Plex dashboard should show the stream as local and direct, not "Indirect".

Plex's account rules for remote playback can change. If a tailnet stream is still treated as remote and asks for a paid pass, record what Plex showed here.
