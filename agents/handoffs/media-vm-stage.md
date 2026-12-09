# Media guest provisioning

Updated: 2026-12-09. The owner directed implementation to proceed after reviewing the [Phase 1 findings](media-phase-1-audit.md). The audit and source PRs merged after successful checks on their exact heads. [Audit PR #17](https://github.com/kevinofsydney/homelab/pull/17) · [Source PR #18](https://github.com/kevinofsydney/homelab/pull/18)

## Deployed and verified

- The repository clone helper created dedicated VM 150 from the approved template with 2 vCPUs, 3072 MiB RAM, a 30 GiB virtual disk and autostart disabled. The guest runs Ubuntu 24.04.5. Cloud-init finished, and the QEMU guest agent responds.
- The media firewall was rendered with verified site values, applied while the VM was stopped and compiled before boot. From the guest, QNAP TCP 2049 and 32400 were reachable. QNAP TCP 22 and 443 and Proxmox TCP 22 and 8006 were blocked. DNS and outbound HTTPS worked.
- The initial guest lacked an active guest agent. The SSH public host key was read from the stopped guest's root filesystem through the trusted Proxmox session, using a read-only mount without journal replay. The operator workstation pinned that key before guest SSH. The guest now accepts operator key authentication and disables root, password and keyboard-interactive SSH.
- Installed the Ubuntu NFS client, QEMU guest agent, Docker Engine 29.9.2, Compose 5.6.1 and Tailscale 1.104.2. Docker is running with zero containers. The merged source is checked out at `f831769f6dafae1538080cdbe22b9493131f1449` and all five pinned images are cached. The media systemd unit is installed and disabled.
- Host available RAM was 10.69 GiB immediately before first boot and 8.05 GiB in a later staging sample, with zero observed swap-in and swap-out, 99–100% CPU idle, and zero current memory pressure. The future migrated n8n workload remains unmeasured.

## Remaining work

1. Verify the VM's DHCP reservation, configure persistent mount and startup using the exact export and verify reboot recovery. Runtime mounting and service startup are already verified.
2. Establish authorised content sources and household identities through private configuration. Enable automatic search after source approval and review Tailnet grants before enabling private Seerr publishing.
3. Complete authorised request and playback checks, remaining failure tests, and backup integration per the [media runbook](../../docs/media-stack.md).

## Live application startup

- The owner created the dedicated share and saved its rule in QTS. Both active export entries for the share were checked. They allow only the media VM, with read/write, sync, reserved source ports and root squash. The existing exports and Plex folder mappings were preserved.
- The NAS accepted NFSv4.0. The NFSv4.1 attempt returned protocol unsupported, so the guest uses NFSv4.0 without changing global QTS settings. The exact mount was verified before creating the media tree. A disposable write and cross-directory hardlink using the service UID succeeded. The test files were removed.
- With the stack stopped and export unmounted, the startup wrapper rejected the missing mount and the SSD fallback stayed empty. Remount and restart succeeded. The runtime mount and media service remain outside autostart until the address reservation and persistent configuration are verified.
- All five containers became healthy. Radarr and Sonarr have the new movie and TV roots, respectively. Each passed a qBittorrent connection test with its own category. The downloader uses NAS folders and has automatic router port mapping disabled. Prowlarr connections to both managers passed. No indexers or downloads were added.
- The VM joined the Tailnet with incoming connections shielded. The operator SSH tunnel returned Seerr HTTP 200 on Titan loopback. The owner completed Plex sign-in and selected both existing libraries. Seerr's authenticated API verified each manager from inside the Compose network, and both are saved as defaults using the `HD-1080p` profiles and verified library roots. Automatic search is disabled pending authorised sources. The qBittorrent Web UI password is stored in a root-only file on the VM and is also used by the managers. Keep it in private storage with the other application credentials.

Keep machine addresses, the real NAS export values, host keys and authentication information out of Git. Existing local pin and address files are in ignored operator workspace storage. No new secrets need to be recorded.
