# Media guest provisioning

Updated: 2026-12-09. The owner directed implementation to proceed after reviewing the [Phase 1 findings](media-phase-1-audit.md). The audit and source PRs merged after successful checks on their exact heads. [Audit PR #17](https://github.com/kevinofsydney/homelab/pull/17) · [Source PR #18](https://github.com/kevinofsydney/homelab/pull/18)

## Deployed and verified

- The repository clone helper created dedicated VM 150 from the approved template with 2 vCPUs, 3072 MiB RAM, a 30 GiB virtual disk and autostart disabled. The guest runs Ubuntu 24.04.5. Cloud-init finished, and the QEMU guest agent responds.
- The media firewall was rendered with verified site values, applied while the VM was stopped and compiled before boot. From the guest, QNAP TCP 2049 and 32400 were reachable. QNAP TCP 22 and 443 and Proxmox TCP 22 and 8006 were blocked. DNS and outbound HTTPS worked.
- The initial guest lacked an active guest agent. The SSH public host key was read from the stopped guest's root filesystem through the trusted Proxmox session, using a read-only mount without journal replay. The operator workstation pinned that key before guest SSH. The guest now accepts operator key authentication and disables root, password and keyboard-interactive SSH.
- Installed the Ubuntu NFS client, QEMU guest agent, Docker Engine 29.9.2, Compose 5.6.1 and Tailscale 1.104.2. Docker is running with zero containers. The merged source is checked out at `f831769f6dafae1538080cdbe22b9493131f1449` and all five pinned images are cached. The media systemd unit is installed and disabled.
- Host available RAM was 10.69 GiB immediately before first boot and 8.05 GiB in a later staging sample, with zero observed swap-in and swap-out, 99–100% CPU idle, and zero current memory pressure. The future migrated n8n workload remains unmeasured.

## Remaining work

1. Verify a stable LAN address for the VM. Create the dedicated share on the audited QNAP ext4 volume using authenticated QTS administrator access. QNAP SSH key access worked, but noninteractive `sudo` was unavailable, and the QTS shared-folder CLI requires an authenticated session. Restrict NFS to the guest and use root squash. Preserve the active exports and both existing Plex library folders.
2. Configure and verify the exact mount, then create the approved paths on the export. Verify service identity access and hardlinks. Apply the [mount-gated Compose deployment](../../compose/media/README.md). The guest has no media mount and no media directories on an SSD fallback.
3. Enrol the guest in the existing Tailnet using administrator sign-in. The daemon reports `NeedsLogin`. Review private Seerr access before serving it. Supply authorised content sources and household identities through private configuration.
4. Complete application setup, request and playback checks, failure and reboot tests, and backup integration per the [media runbook](../../docs/media-stack.md).

Keep machine addresses, the real NAS export values, host keys and authentication information out of Git. Existing local pin and address files are in ignored operator workspace storage. No new secrets need to be recorded.
