# Media guest provisioning

Updated: 2026-12-17. The owner directed implementation to proceed after reviewing the [Phase 1 findings](media-phase-1-audit.md). The audit and source PRs merged after successful checks on their exact heads. [Audit PR #17](https://github.com/kevinofsydney/homelab/pull/17) · [Source PR #18](https://github.com/kevinofsydney/homelab/pull/18)

## Deployed and verified

- The repository clone helper created dedicated VM 150 from the approved template with 2 vCPUs, 3072 MiB RAM, a 30 GiB virtual disk and autostart disabled. The guest runs Ubuntu 24.04.5. Cloud-init finished, and the QEMU guest agent responds.
- The media firewall was rendered with verified site values, applied while the VM was stopped and compiled before boot. From the guest, QNAP TCP 2049 and 32400 were reachable. QNAP TCP 22 and 443 and Proxmox TCP 22 and 8006 were blocked. DNS and outbound HTTPS worked.
- The initial guest lacked an active guest agent. The SSH public host key was read from the stopped guest's root filesystem through the trusted Proxmox session, using a read-only mount without journal replay. The operator workstation pinned that key before guest SSH. The guest now accepts operator key authentication and disables root, password and keyboard-interactive SSH.
- Installed the Ubuntu NFS client, QEMU guest agent, Docker Engine 29.9.2, Compose 5.6.1 and Tailscale 1.104.2. Docker is running with zero containers. The merged source is checked out at `f831769f6dafae1538080cdbe22b9493131f1449` and all five pinned images are cached. The media systemd unit is installed and disabled.
- Host available RAM was 10.69 GiB immediately before first boot and 8.05 GiB in a later staging sample, with zero observed swap-in and swap-out, 99–100% CPU idle, and zero current memory pressure. The future migrated n8n workload remains unmeasured.

## Remaining work

1. Establish authorised content sources and enable automatic search after source approval. The owner requested owner-only Seerr access for now. When household access is requested, verify a TCP 443 grant for the chosen identity and add that user's Plex account to Seerr with request permissions.
2. Complete authorised request and playback checks and verify the first scheduled media VM backup and isolated restore per the [media runbook](../../docs/media-stack.md).
3. Verify ordinary Windows resolution of the Tailnet name on the operator workstation. A pinned direct HTTPS test succeeds and the loopback SSH tunnel remains an available access path.

## Live application startup

- The owner created the dedicated share and saved its rule in QTS. Both active export entries for the share were checked. They allow only the media VM, with read/write, sync, reserved source ports and root squash. The existing exports and Plex folder mappings were preserved.
- The NAS accepted NFSv4.0. The NFSv4.1 attempt returned protocol unsupported, so the guest uses NFSv4.0 without changing global QTS settings. The exact mount was verified before creating the media tree. A disposable write and cross-directory hardlink using the service UID succeeded. The test files were removed.
- With the stack stopped and export unmounted, the startup wrapper rejected the missing mount and the SSD fallback stayed empty. Remount and restart succeeded.
- All five containers became healthy. Radarr and Sonarr have the new movie and TV roots, respectively. Each passed a qBittorrent connection test with its own category. The downloader uses NAS folders and has automatic router port mapping disabled. Prowlarr connections to both managers passed. No indexers or downloads were added.
- The VM joined the Tailnet with incoming connections shielded. The operator SSH tunnel returned Seerr HTTP 200 on Titan loopback. The owner completed Plex sign-in and selected both existing libraries. Seerr's authenticated API verified each manager from inside the Compose network, and both are saved as defaults using the `HD-1080p` profiles and verified library roots. Automatic search is disabled pending authorised sources. The qBittorrent Web UI password is stored in a root-only file on the VM and is also used by the managers. Keep it in private storage with the other application credentials.

## Persistent startup and private access

- The owner confirmed the router reservation and the guest kept its address through reboot. The first reboot exposed a double-layer automount check failure. After applying the fix in [PR #22](https://github.com/kevinofsydney/homelab/pull/22), a second reboot mounted the intended NFSv4.0 export and started all five healthy containers. Proxmox VM autostart is enabled.
- The guest's effective inbound Tailnet rules selected only the owner's devices when HTTPS was enabled. Tailscale Serve publishes only the Seerr HTTPS endpoint. A direct request pinned to the Tailnet address returned HTTP 200 with a valid certificate after reboot. The operator workstation's ordinary Windows DNS still fails to resolve the new MagicDNS name.
- The media guest is included in the existing Proxmox backup job. Existing membership, storage, timing and retention were preserved. A scheduled media VM backup or restore has yet to be observed. The mounted media remains on the NAS and is outside the VM disk backup.

## Application state check (2026-12-10)

Read-only check from the guest of each app's configuration and API. No settings were changed.

- Radarr, Sonarr and Prowlarr have `AuthenticationMethod` set to `None`. Each shows the first-launch "Authentication Required" dialog. The owner must set a Forms login on each one before any other admin work. Item 1 of the [owner setup checklist](../../compose/media/README.md#owner-setup-checklist) covers this.
- Radarr and Sonarr: their library roots are accessible, and qBittorrent is enabled with the `movies` and `tv` categories. Both apps have the default quality profiles and no indexers. Their only health warnings are the two "no indexers" messages for RSS sync and automatic search.
- Prowlarr has Radarr and Sonarr as applications and no indexers or download clients.
- qBittorrent: the default save path is `/data/downloads` and the incomplete path `/data/downloads/incomplete` is enabled. The `movies` and `tv` categories save to their NAS folders. A Web UI password is set and router port forwarding is disabled.
- Seerr automatic search remains disabled pending sources.
- An owner-reported "connection refused" on the admin UIs came from a workstation tunnel that forwarded only Seerr's port. The containers were healthy. The README now documents a single tunnel that forwards all five ports.

## Owner setup check (2026-12-14)

Read-only check after the owner completed the checklist:

- Radarr, Sonarr and Prowlarr use Forms authentication.
- The owner added one private-tracker indexer in Prowlarr, which synced to Radarr and Sonarr. Neither app reports any health warnings.
- Seerr automatic search is enabled for Radarr. It is still disabled for Sonarr.
- qBittorrent has no torrents yet and no category seeding limits. Incoming peer ports are still unpublished, so seeding is outbound-only until the owner approves opening a port.

## End-to-end movie test and admin tunnel (2026-12-15)

- The first movie request was searched manually in Radarr, downloaded, and imported into the movie root as a hardlink (link count 2). The file is world-readable. Plex did not show it until the owner added the new movie and TV folders to the existing Plex libraries, keeping the existing folders. The owner then confirmed the movie appears in Plex.
- qBittorrent saved the torrent under `/data/downloads`, not the category folder, because automatic torrent management is off. Hardlinking still worked. The owner was asked to set the default torrent management mode to Automatic.
- Seerr sent that request to Radarr with `searchForMovie: false`, even though the Radarr service has search enabled now. Watch whether new requests start a search.
- Admin access dropped after the operator workstation slept. Added `scripts/media-tunnel.ps1`, which runs as a per-user logon task and is installed on the workstation. Two recovery cases were tested: a killed ssh, and a supervisor restart with an orphaned ssh.
- Later the same day the whole supervisor stopped. Task result `0xC000013A` (console Ctrl+C or close) left the task idle, because Task Scheduler does not restart a task that exits. No matching sleep or logoff event was found. Hardening: ssh now runs in its own hidden console, the supervisor ignores Ctrl+C, and a 5-minute repeating trigger re-launches it. A mutex keeps one copy. Tested by killing the supervisor: the next trigger restored all five ports 80 s later.

## Admin UIs on the Tailnet (2026-12-17)

- With owner approval, Tailscale Serve publishes Radarr, Sonarr and Prowlarr as Tailnet-only HTTP on their own ports, and qBittorrent as Tailnet-only HTTPS on its port, all under the media Tailnet name. Seerr stays on HTTPS 443.
- The first attempt used HTTPS for all four. The *arr apps returned absolute `http://` login redirects onto the HTTPS-only ports, which fail in a browser. They ignored `X-Forwarded-Proto` both through Serve and on direct loopback requests, so the *arr ports were switched to HTTP Serve.
- Verified from the operator workstation over the Tailnet: the login pages load (HTTP 200 after redirect), unauthenticated APIs return 401 for the *arr apps and 403 for qBittorrent, a qBittorrent login through Serve succeeds, and Seerr is unchanged. Before publishing, the *arr apps were confirmed to have Forms authentication with "Authentication Required: Enabled", and qBittorrent to have no localhost authentication bypass.
- Every device on the owner's Tailnet account can reach these ports. Restricting them to specific devices needs a Tailnet policy grant, which is not done. The workstation tunnel task remains installed as a fallback.

## Freeleech preference (2026-12-17)

- At the owner's request, a `Freeleech` custom format was added in Radarr and Sonarr through their APIs. It uses an indexer-flag condition: Radarr `G Freeleech` (value 1), Sonarr `Freeleech` (value 1). It is scored +1000 in every quality profile, with the minimum format score left at 0. Non-freeleech releases are still allowed.
- The owner had also enabled the indexer's **Freeleech Only** filter in Prowlarr. While that filter is on, every result is freeleech and the custom format has no effect. A Radarr release search returned 30 results, all flagged `G_Freeleech`. To prefer freeleech rather than require it, turn the filter off.
- The owner then turned the filter off. Verified with a Radarr release search: 50 results, 29 of them freeleech. Among releases the profile allows, the freeleech copies ranked first within each quality. The quality order was unchanged (Remux-1080p ahead of Bluray-1080p). The first movie download was itself a freeleech release.
- The *arr apps rank quality before custom format score. A freeleech release only wins over a non-freeleech one of the same quality, or within a quality group.
- Indexer seed limits are ratio 1.1 or 14 days. After that, the managers remove the torrent, and the library hardlink keeps the file.

Keep machine addresses, the real NAS export values, host keys and authentication information out of Git. Existing local pin and address files are in ignored operator workspace storage. No new secrets need to be recorded.
