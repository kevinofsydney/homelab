# Home Assistant OS trial VM

**Status (2026-12-14): deployed for a seven-day trial.** See [Hermes diagnostics](ha-hermes-status.md) for the read-only status path. Feasibility evidence: [handoff](../agents/handoffs/home-assistant-feasibility.md).

A seven-day, reversible trial of Home Assistant OS (HAOS) as VM 160 on the Proxmox host. Household devices, vendor apps, Alexa and Google Home routines, router and Wi‑Fi settings stay as they are. Everything the trial adds is listed in the rollback register (ignored `.local/ha-trial-register.md`) before it is applied.

## Live changes from the original plan

The following historical plan is superseded where it differs. The guest has fixed 2048 MiB with ballooning disabled. A host timer checks available memory and swap-ins every minute and requests a graceful shutdown on sustained pressure or at expiry, after checking VM identity. The VM passed its reboot test and autostarts. The UI uses TCP 80 restricted to the workstation and monitoring guest. Do not run unauthenticated checks against /api/. The backup job includes the VM and an initial backup succeeded. The monitoring container reached the UI, but its monitor is pending. Core and ten device entries were verified after restart. Cinema mode runs from 20:00 local time to sunrise. It also checks playback at 20:00. Only the lounge lamp turns off during playback and returns to 60% on pause. Stop restores the original level or off state unless manually overridden. Keep the existing automation ID for diagnostics. For rollback check lamp restoration and revoke the trial API token before shutdown. Reconcile the guard, status feed and trial entries against the private register. Destructive cleanup still requires owner approval.

## Historical readiness and original proposal (2026-12-14, 13:15)

| Check | Result |
| --- | --- |
| Memory available now | 6.1 GiB `MemAvailable`; memory pressure zero |
| Swap | 0.9 GiB held, mostly idle Proxmox API workers. 11 pages swapped in over 30 s: cold, not active |
| Daily low (30-minute peak) | 6.4, 5.5, 5.1, 4.8 GiB over 11–14 Dec, falling as the Hermes VM grows from 2.6 to 5.6 GiB |
| 10 Dec 01:30–02:00 dip (2.4 GiB) | Hermes VM 101 jumped from 2.8 to 7.4 GiB, then fell to 2.5 GiB by 02:30. Other guests were flat |
| 14 Dec 08:02 dip (4.8 GiB) | The 08:00 container scan, which ran 08:00:42–08:02:14 inside the guests. The host-side process peaked at 132 MB |
| VM 160 | Free; the next free ID Proxmox offers is 102, so give 160 explicitly |
| SSD thin pool | 56.0 % used, 153 GiB free; 34.8 % free after 32 GiB (guard 20 %) |
| Backups | `backup-every-3-days` last ran OK on 13 Dec; QNAP NFS export mounted |
| Image | HAOS 18.4 `haos_ova-18.4.qcow2.xz` is the KVM image linked from the official installation page. GitHub publishes its SHA-256 digest, `SHA256SUMS` and a sigstore bundle |

**Assessment.** Deploy without resizing other guests, with a memory guard. A 2 GiB guest on a normal day leaves about 2.8 GiB at the daily low. A repeat of the Hermes 7.4 GiB burst on top would leave under 1 GiB, with 7 GiB of free swap behind it. The VM's balloon floor lets Proxmox reclaim 0.5 GiB from Home Assistant first when the host passes 80 % memory use. Stop the trial VM if `MemAvailable` stays under 1.5 GiB or swap-in stays above zero for 30 minutes.

### Side findings (not part of this trial)

- **No guest disk has `discard=on`.** Space that guests free is never returned to the thin pool. Immich uses 22 GiB inside its guest, but its thin volume holds 79.2 of 80 GiB. Enabling discard on existing VMs changes running infrastructure and needs its own approval (a power cycle per VM, then `fstrim`). VM 160 is created with discard on.
- **Root mail is undeliverable** on the host: `/etc/aliases.db` is missing, so postfix defers every local message.

## Design

| Setting | Value |
| --- | --- |
| VM | 160 `home-assistant`, q35, OVMF (UEFI) with an EFI disk without pre-enrolled keys, `cpu: host`, 2 cores |
| Memory | 2048 MiB, balloon floor 1536 MiB |
| Disk | 32 GiB on `local-lvm`, virtio-scsi-single, `discard=on`, `ssd=1` |
| Network | virtio on `vmbr0`, VM firewall on ([template](../proxmox/firewall/home-assistant.fw.example)) |
| Startup | `onboot: 0` until the first reboot test passes, then `onboot: 1` with a startup order after the other guests |
| Access | LAN on port 8123. Remote access over Tailscale is a separate, later step |
| Backups | VM 160 added to `backup-every-3-days`; Home Assistant's own backups stay inside the VM |
| Maintenance | HAOS updates itself through its Supervisor; owner approves updates in the UI. Not enrolled in fleet (fixed VM list) |

HAOS runs no apt or Docker Compose, so `proxmox/update-watch/update-watch.py`, which reads every running guest, must skip VM 160. Otherwise it reports "could not check" daily.

The firewall drops inbound traffic except the UI from the LAN and two discovery replies: LIFX answers broadcasts on UDP 56700, and mDNS answers on UDP 5353. Neither is matched by connection tracking. Outbound to LAN devices and the internet is allowed; Proxmox and QNAP management are refused. Hermes gets no access.

## Deployment (after approval)

On the Proxmox host, as root:

```bash
mkdir -m 700 /root/haos && cd /root/haos
curl -fLO https://github.com/home-assistant/operating-system/releases/download/18.4/haos_ova-18.4.qcow2.xz
curl -fLO https://github.com/home-assistant/operating-system/releases/download/18.4/SHA256SUMS
grep ' haos_ova-18.4.qcow2.xz$' SHA256SUMS | sha256sum -c -   # also compare with the GitHub asset digest
xz -d haos_ova-18.4.qcow2.xz
qm create 160 --name home-assistant --machine q35 --bios ovmf --ostype l26 \
  --cpu host --cores 2 --memory 2048 --balloon 1536 --agent enabled=1 \
  --scsihw virtio-scsi-single --net0 virtio,bridge=vmbr0,firewall=1 --onboot 0 \
  --efidisk0 local-lvm:1,efitype=4m,pre-enrolled-keys=0
qm disk import 160 haos_ova-18.4.qcow2 local-lvm
qm set 160 --scsi0 local-lvm:vm-160-disk-1,discard=on,ssd=1 --boot order=scsi0
qm disk resize 160 scsi0 32G
install -m 600 home-assistant.fw /etc/pve/firewall/160.fw   # rendered from the template
qm start 160
```

Check the imported volume name with `qm config 160` before `qm set`. Then:

1. Find the address from the guest agent or the router's client list; open `http://<address>:8123`.
2. **Owner** creates the Home Assistant administrator account (no agent enters passwords). Set the location, Australia/Melbourne, metric and AUD.
3. Update Home Assistant Core to 2026.12.2 or later before adding any integration. The installation page carries a critical security notice for earlier releases.
4. Confirm the balloon driver is active (`qm monitor 160` → `info balloon`), then reboot the VM and check the UI returns. Set `onboot 1`.
5. Add VM 160 to the backup job's `vmid` list; run one manual backup to `qnap-backups`.
6. Add the `update-watch` skip for VM 160 and an Uptime Kuma HTTP check on port 8123.
7. Integrations in order: LIFX, then Apple TV (owner enters the PIN), then Tapo and plugs. Cameras, TV, kettle and voice assistants come after the first three work.

## Rollback

1. Disable automations in Home Assistant; restore any device setting the register lists.
2. `qm shutdown 160`; leave it off 24–48 hours and confirm vendor apps, voice routines and lights still work.
3. Remove VM 160 from the backup job, the Kuma check and the `update-watch` skip; remove any tailnet device and vendor-app authorisations it created.
4. Deleting the VM, its disks (`qm destroy 160`) and its backup archives needs separate owner approval.
