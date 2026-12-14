# Task: Home Assistant OS VM feasibility (read-only)

Updated: 2026-12-11
Status: superseded 2026-12-14 by the readiness check and deployment plan in [docs/home-assistant.md](../../docs/home-assistant.md)
Branch or worktree: `docs/home-assistant-feasibility`
PR: this handoff's PR

## Scope and decisions

The owner is considering Home Assistant OS as a Proxmox VM to automate existing devices: LIFX bulbs, Tapo cameras, smart plugs (brands not supplied), a Tuya kettle, an Apple TV 4K, Amazon Alexa and Google Home. The trial sizing is **2 vCPU, 2 GiB RAM and a 32 GiB disk on the Dell SSD** (above the Home Assistant OS minimum). The owner wants to keep IoT isolation where it exists and keep household services private. Alexa and Google Home keep their current routines during the trial.

Planning threshold (proposal, not a rule): about 6 GiB host memory available during a busy period before adding the VM, to keep about 4 GiB margin afterwards. Continuous camera recording and video analytics are out of scope for this sizing.

Nothing was deployed. No VM was created, no device was paired and no router, firewall or Proxmox setting was changed.

## Work completed (read-only checks, 2026-12-11)

### Host memory

- Six guests running (100, 101, 120, 130, 140, 150), allocating 18 vCPU and 34 GiB against about 31 GiB usable host RAM. None has a lower balloon minimum, so nothing is reclaimed automatically.
- Instantaneous, afternoon, 12.5 h after a host reboot: **9.9 GiB available**, no swap use, memory/CPU/IO pressure zero, CPU about 98 % idle.
- Per-guest QEMU resident memory at that moment: Immich about 7.5 GiB (of 8), n8n about 3.0 GiB (of 3, full), home-services 2.7, Hermes 2.5, media 2.5, **dev VM only about 1 GiB of 8**. The dev VM is the largest unused reservation and can grow back to 8 GiB under a coding workload.
- Week RRD (4–11 Dec, 30-minute points; the media VM ran from 9 Dec onwards):
  - Lowest 30-minute **average** available: **6.3 GiB** (10 Dec, 01:30–02:00).
  - Lowest available from the 30-minute **peak** memory use: **2.4 GiB** (same window). A root session on the host started at 01:15; its cause was not identified. Swap reached only about 40 KiB and memory pressure peaked at 0.15 %.
  - Peak host CPU in any 30-minute point: 24 %.

Assessment: CPU is not a constraint. Memory passes the 6 GiB guideline on averages but not on the brief peak. Adding a 2 GiB guest would leave about 4.3 GiB on the worst average and about 0.4 GiB at the observed peak. Representative concurrent load across all six guests (photo processing, OCR, active coding, n8n workflows) has still not been measured.

### SSD thin pool

`local-lvm` was 49.3 % used with about 176 GiB free on the 347.9 GiB pool (metadata 2.0 %). A 32 GiB disk would leave about 144 GiB (41 %) free, well above the clone script's 20 % guard. The root filesystem had 76 GiB free.

### IoT network reachability

The router was not accessed, so whether the IoT SSID is a plain second SSID, uses Device Isolation or is a Guest Network is **still unconfirmed** in the router UI. Evidence from the wired LAN:

- A read-only LIFX discovery broadcast (GetService) from the Proxmox host got answers from **5 LIFX bulbs** (15 replies to 3 broadcasts, seen with `tcpdump` on the host bridge). The bulbs share the wired LAN's subnet and their unicast replies reach a wired host, so they are **not isolated from the main LAN** today.
- The host's own Python listener did not receive those replies: the Proxmox **host firewall drops them** (status enabled/running). This is a host firewall effect, not a router one. A Home Assistant VM with the Proxmox VM firewall enabled will need inbound rules for LIFX (UDP 56700) and mDNS (UDP 5353), because replies to broadcast discovery are not matched by connection tracking.
- An mDNS query from the host received answers for `_airplay._tcp` (3 responders), `_companion-link._tcp` (1, consistent with the Apple TV) and `_hap._tcp` (3). No `_googlecast._tcp` answers were received.
- Tapo, smart plug and Tuya devices were not probed: their models are unknown and Tapo discovery uses a different protocol.

Consequence: if the owner believes the IoT Wi‑Fi isolates devices from the main LAN, that is not true for the LIFX bulbs. If the owner wants real isolation, the BE700's guest network or Device Isolation would cut Home Assistant off unless the BE700 can allow one host through; TP-Link guest permissions usually cannot express a per-host exception. Check **Advanced → Security → Device Isolation** and **Advanced → Wireless → Guest Network → Guest Permissions** before relying on either.

### Device compatibility (from Home Assistant integration docs, not tested)

| Device | Path | Status |
| --- | --- | --- |
| LIFX bulbs | Local LAN (`lifx` integration) | Bulbs answer discovery from the wired LAN; expected to work once VM firewall rules allow UDP 56700 |
| Apple TV 4K | Local (`apple_tv`, pairing on the TV) | Device discovered over mDNS; play/pause reporting per app must be tested |
| Tapo cameras | Local (`tplink` integration; camera account credentials) | Model numbers needed; motion events and live view are model-dependent |
| Smart plugs | Depends on brand | Brands and models needed; power reporting is model-dependent |
| Tuya kettle | Cloud (`tuya` integration) | Model needed; a "boil finished" state may not be exposed |

## Remaining work

1. Owner: supply Tapo camera and plug models, plug brands and the kettle model.
2. Owner: say whether IoT isolation from the main LAN is wanted, and read the two BE700 settings above.
3. Decide memory headroom before creating the VM. Options: (a) reduce dev VM 100 from 8 to 6 GiB (it used about 1 GiB when measured); (b) set a balloon minimum on the dev VM; (c) identify the 10 Dec 01:30–02:00 peak and measure a busy period first. Each changes running infrastructure and needs owner approval.
4. If approved: create the VM (2 vCPU, 2 GiB, 32 GiB on `local-lvm`, onboot, behind the Proxmox VM firewall with LIFX and mDNS inbound rules), keep it off public ingress, reach it over Tailscale, add it to the backup job.

## Coordination and approval

Read-only checks only; the LIFX and mDNS discovery queries ask devices to identify themselves and change nothing. Raw outputs (addresses, MACs, host names) stayed in the operator's temporary scratch space and are not in Git. VM creation, memory changes to existing guests, firewall rules, device pairing and router changes all need explicit owner approval.
