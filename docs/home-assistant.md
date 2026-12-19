# Home Assistant runbook

**Retained on VM 160 by owner decision on 19 December 2026.** The host no longer shuts down HA at the original trial deadline. Autostart, memory protection, monitoring and backup membership remain enabled. The separate Hermes diagnostic and approval services retain their own expiry on 21 December at 13:47:22 AEDT. Keeping the VM does not extend those permissions.

To create or edit a rule, follow the [automation handoff](../agents/handoffs/home-assistant-automations.md). Start with the [automation register](home-assistant-automations.md) for the three saved rules and their enabled states, test procedures and how to record changes. Use the ignored `.local/ha-trial-register.md` for site values, prior state and reversal details. The [feasibility review](../agents/handoffs/home-assistant-feasibility.md) and [original proposal at PR 48](https://github.com/kevinofsydney/homelab/blob/ae6193e72634828708947d22fa0a08592cd2e6ae/docs/home-assistant.md) are historical. In particular, the proposed memory floor and UI port changed.

## Deployment verified on 14 December

| Component | Deployed state |
| --- | --- |
| VM | HAOS 18.4 from the official KVM image checked against the asset digest and SHA256SUMS. Core 2026.12.2 was verified before adding integrations. |
| Hardware | q35, OVMF without pre-enrolled keys, host CPU, two cores, fixed 2048 MiB, ballooning disabled. EFI disk and 32 GiB SCSI disk on local-lvm with SSD and discard enabled. |
| Startup | Reboot test passed. Autostart enabled with no explicit startup order. No existing guest was resized. |
| Network | Virtio on vmbr0 with a VM firewall. Private HTTP on TCP 80 is limited to the workstation and monitoring guest. LAN discovery replies use UDP 56700 and 5353. Host and NAS management addresses and IPv6 egress are blocked. No public ingress or router changes. |
| Backup | The existing three-day job includes VM 160. A manual non-pruning backup succeeded on the mounted QNAP export before onboarding. That archive predates the household configuration. Verify a newer backup before relying on it for recovery. |
| Monitoring | The [Kuma monitor](#uptime-kuma-monitor) checks the private homepage every minute. The host update watcher excludes VM 160. Keep that exception when redeploying the watcher. HAOS uses Supervisor updates. |
| Access | The owner created the administrator account. The workstation stores a long-lived API token encrypted for its Windows user outside Git. Neither Hermes nor the diagnostics service receives that token. The LAN UI and local API use HTTP. Probe the landing page for reachability and authenticate API calls. Unauthenticated API probes produced repeated login warnings and were corrected. |

The original [firewall example](../proxmox/firewall/home-assistant.fw.example) allows broader UI access on the old port. Do not apply it as the deployed policy. Compare the live rules with the private register before making changes.

## Uptime Kuma monitor

**Live on 14 December 2026.** Reopening the monitor confirmed the settings below and the existing Telegram provider assignment. Three consecutive checks returned HTTP 200 with the title present, one minute apart. Kuma reported a successful provider test and the test message was observed in the intended chat. No outage was simulated.

### Setup and verification

1. In the existing authenticated [Kuma](../compose/uptime-kuma/README.md) dashboard, search by name and URL. If a matching monitor exists, inspect it and report any differences without editing or duplicating it. Record the prior state and intended reversal in the private trial register.
2. Confirm the existing Telegram provider's destination against the owner's designated alerts chat using private records or the authenticated chat. Keep tokens and chat identifiers private. If the destination is ambiguous, stop before sending. Use the existing provider without changing its settings.
3. Create **Home Assistant** as an HTTP(s) Keyword monitor. Use GET on `http://<private-ha-address>/` with the exact keyword `<title>Home Assistant</title>`, inversion off and only HTTP 200 accepted. Use a 60-second heartbeat, two retries, a 60-second retry interval and a 10-second request timeout. Select the verified Telegram provider. Avoid unauthenticated API probes because they generate failed-login alerts.
4. Reopen the saved monitor. Check its settings and provider assignment. Record three consecutive successful scheduled heartbeats with distinct timestamps. Send one provider test and verify receipt in the intended chat where possible. Record Kuma's send result and observed receipt separately. Keep Home Assistant running throughout.
5. Record the monitor ID, evidence and rollback in the private register. Update this status and shared context with sanitised results. The check covers the web page only. Device control and automation execution require separate checks.

**Rollback.** Before a planned trial shutdown, pause only the monitor created for this trial. If the trial resumes, re-enable it and verify fresh heartbeats. When retiring the trial with approval, match the recorded ID and URL, remove only that monitor and confirm the shared provider and other monitors are intact. Log the outcome in the private register.

## Household changes

Ten trial integration entries were loaded at the last check. Existing integrations remain separate.

| Integration | Outcome and limits |
| --- | --- |
| LIFX | Five lights added by direct address. Readback verified. Cinema mode for one lamp was switched off by owner request on 15 December. No vendor schedules have been migrated or removed. |
| Apple TV | Paired by the owner. YouTube reported play, pause and resume. Other apps and ad transitions remain untested. |
| TP-Link | Two P100 fan plugs and two C200 cameras. The owner confirmed third-party compatibility and signed in through Home Assistant. No power or energy sensors on the plugs. The camera entries expose detection controls without motion-event sensors. Home Assistant live view is off. No recording or analytics were added. |
| Areas | Three overlapping living areas became one with two aliases. The speaker, lamp, playback device, fan and camera share the area. Existing entity IDs were preserved. The private area snapshot records prior assignments. |

Alexa, Google Home and vendor routines remain in place. Independent voice control still needs a household test. Samsung TV and kettle integration remain pending.

## Remote troubleshooting

- [Stage 1, diagnostics](ha-hermes-status.md) publishes a restricted snapshot every minute. The receiver rejects unexpected fields and suppresses stale states.
- [Stage 2, assisted control](ha-approved-actions.md) uses a separate proposal service and owner confirmation on Tailscale. No direct Hermes route to the Home Assistant API was added. The test interlock still needs a successful owner confirmation at the time of review.
- The private Telegram menu has 61 commands. `/homeassistant` is fourth, preserving the previous 60. If rebuilding the gateway, preserve the existing three priorities, append the skill to `platforms.telegram.extra.command_menu.priority` and set `max_commands` to 61. Telegram registration and the private command list were verified. Remove the trial override when retiring the skill.

## Guard and recovery

On 18 December at 08:32 AEDT the guard latched a memory stop. Host history showed about 1 GiB headroom near 08:30. Morning scans coincided with the fall, but the recorded reason does not identify the responsible workload or counter. On 19 December, with approval, we confirmed the identity, active timer, future deadline, clear pressure counters, over 7 GiB available, zero swap use and current backup. We archived the memory latch, restored autostart and started the guest. Verify the homepage from the monitoring guest and check fresh guard samples. Never clear an expiry or automatically restart under pressure. The retention decision later removed the calendar stop.

The host timer `ha-trial-160.timer` checks VM identity and samples memory roughly every minute. Separate counters track available memory below 1.5 GiB and continuous swap-ins. Either condition lasting 30 minutes records a stop, clears autostart and requests graceful shutdown without forcing power off. A sampling gap resets the pressure window. The guard was tested with synthetic inputs. Check the actual VM status after a stop request.

Read-only checks include `qm status 160`, `qm config 160`, `systemctl status ha-trial-160.timer` and `journalctl -u ha-trial-160.service`. Verify the NFS mount and current backup listing. The thin pool is overcommitted and does not auto-expand. Check actual free space. Do not change other guests as part of this trial.

### Retention and recovery after a host rebuild

The existing timer and state file keep their original names for compatibility with the fleet scan check. In `/root/haos/guard.py`, only the pressure result (`if trip:`) creates a new memory latch. The old deadline file is inert. Preserve the identity check, existing latch handling, sampling windows and graceful stop. After restoring a host backup check the guard before enabling the timer. The archived `guard.py.before-retention` enforces the old deadline and would stop HA after that date. Only restore it with a newly approved future deadline and a deliberate return to a trial.

Run `python3 /root/haos/guard.py test`, verify a successful scheduled sample in the journal, check VM status and autostart, then verify consecutive homepage keyword checks.

## Optional retirement with separate approval

1. Pause the [trial monitor](#uptime-kuma-monitor) before shutdown. Review approved actions and allow playback to stop. Verify the lamp was restored or deliberately overridden. Restore any vendor schedules paused for testing. Capture the current configuration privately and check backup coverage.
2. Disable the three rules per the [register](home-assistant-automations.md). Stop new proposals first. Follow the two Hermes rollback procedures independently, including grants, skill, menu, services and keys. The expiry checks stop delivery but do not remove the configuration.
3. While the UI is available, reconcile new pairings and authorizations with the owner. Revoke the operator token when retiring access. Preserve unrelated accounts and settings. Check whether third-party compatibility was already enabled before reverting it. Old archives may contain credentials.
4. Confirm the VM is off. Leave it off for 24–48 hours and verify vendor apps, physical controls, lighting schedules, Alexa and Google Home. Record failures and the owner's keep or remove decision. Do not bypass the guard to restart the VM.
5. If retiring, reconcile backup membership, monitoring, update-watch exclusion, firewall, guard, staging files and private credentials. Preserve all unrelated changes. Deleting the VM, volumes or archives requires separate approval.

## Change history

| Change | Evidence |
| --- | --- |
| Feasibility and capacity review | [PR 44](https://github.com/kevinofsydney/homelab/pull/44) and [PR 48](https://github.com/kevinofsydney/homelab/pull/48) |
| Diagnostics and deployment record | [PR 49](https://github.com/kevinofsydney/homelab/pull/49) |
| Independent approvals and restricted actions | [PR 50](https://github.com/kevinofsydney/homelab/pull/50) |
| Evening cinema mode | [PR 51](https://github.com/kevinofsydney/homelab/pull/51) |
| Homepage monitoring and Telegram verification | [PR 54](https://github.com/kevinofsydney/homelab/pull/54) |
