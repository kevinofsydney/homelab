# Home Assistant automation register

**Creating or editing a rule?** Follow the [agent handoff](../agents/handoffs/home-assistant-automations.md) for access, in-place edits, tests and rollback. The [Kuma uptime alert](home-assistant.md#uptime-kuma-monitor) runs outside Home Assistant.

Checked 15 December 2026. HA-001 is switched off by owner request. The two Hermes rules remain enabled. The [trial runbook](home-assistant.md) covers the VM and rollback.

| Record | Purpose | When it runs | Evidence still needed |
| --- | --- | --- | --- |
| [HA-001](#ha-001-cinema-mode) | Cinema mode | Off by owner request | Test only if re-enabled |
| [HA-002](#ha-002-hermes-diagnostics) | Publish a status sample | Every minute until expiry | Check freshness from the owner's phone away from home |
| [HA-003](#ha-003-approved-requests) | Collect an approved request | Every 15 seconds until expiry | Complete the owner test before a real action |

## HA-001 Cinema mode

**Off since 15 December 2026 by owner request.** The saved automation is unchanged. It was disabled during a pause. The lamp returned from 60% to its saved level of approximately 10% and the session helper returned to idle. Both Hermes rules stayed on. The diagnostics summary may report degraded while lighting is off. Leave the rule off until the owner requests otherwise.

To edit or re-enable, open Settings > Automations & scenes > Automations and find the Apple TV lighting rule. Select its name to edit, or use its switch to enable it. Check that the helper is idle before enabling. The behaviour below applies only when enabled.

**Original setup, 14 December 2026.** The owner changed the earlier sunset and 10% dimming rule in place. There is only one playback automation. Its original ID and session helper are shared with diagnostics.

| Event | Effect on the single lounge lamp |
| --- | --- |
| Playback starts from 20:00 local time until sunrise, or is already running at 20:00 | Save the previous brightness or off state, then switch off |
| Playback pauses during a session | Turn on at 60% |
| Playback resumes | Switch off without replacing the saved state |
| Playback ends or sunrise arrives | Restore the saved state unless an override took priority |
| A different power or brightness setting is observed during the session | Yield until the end of the session |

Playing and paused must persist for two seconds. The end states (idle, off, standby or on) must persist for five seconds. The rule watches lamp changes for three seconds and checks again on Home Assistant startup. The 20:00 start still applies when sunset is later. Pausing alone does not start a session. Only brightness and power are managed. The helper records the session phase and saved brightness. Keep it intact until restoration.

**Evidence.** Apple TV reported YouTube playing, paused and playing again. Nineteen simulated cases passed and a daytime trace skipped the lamp action. Those checks do not demonstrate physical switching or reliable playback states in every app.

**Acceptance.** After 20:00 start with a known brightness. Play, pause, resume and stop. Check off, 60%, off and the original level. Repeat from off. During a separate session change the lamp manually and confirm the rule yields. Compare the automation trace with the light history if an expected transition is missing.

**Undo.** End playback first and confirm restoration. If the lamp is wrong, check the saved value and any manual change before correcting it. Disable the rule and restore the private pre-change snapshot if reverting to the previous version. Do not enable both versions.

### LIFX, Alexa and Google Home

Keep existing routines during the trial. The Home Assistant list cannot establish what is scheduled in the vendor apps. Check the target bulb, groups, scenes, whole-home actions, fades and sunrise or sunset offsets. A competing change can look like a manual override. A schedule that switches off an already-off bulb may produce no observable state change.

If a conflict is confirmed, record the original days, times, offsets, targets, fade, power, brightness and enabled state privately. With owner agreement, pause only the overlapping rule or isolate the affected bulb. Preserve unrelated lights. Check the paired on and off schedules separately. Restore paused rules before the 24–48 hour independence test. Delete nothing during the trial.

## HA-002 Hermes diagnostics

**Enabled · 14 December 2026 · single.** A time pattern runs every minute before the trial deadline and calls the trial REST publisher. VM 130 holds one sample in memory. Hermes can read selected switch and light states, Apple TV state, brightness, sun, automation status, helper phase and timing. See [field limits and receiver checks](ha-hermes-status.md).

**Evidence.** Consecutive samples reached the agent account. Invalid fields and writes to the read endpoint were rejected. Samples older than three minutes are withheld. A trigger time can include a skipped run. Camera switches convey no motion or video.

**Undo.** Disable publishing and follow the [receiver rollback](ha-hermes-status.md#rollback). The independent host shutdown guard does not depend on this automation.

## HA-003 Approved requests

**Enabled · 14 December 2026 · single.** The poller runs every 15 seconds before expiry. Empty polls stop at the first condition. A verified receipt selects exactly one of 20 fixed actions or a harmless test. Five lights support on, off and individual integration reload. Two fan plugs support on and off. Apple TV supports integration reload. Cameras are excluded.

**Approval.** In a private Telegram chat send `/homeassistant test` with Tailscale connected. Verify the target on the independent review page and approve once within two minutes. After every broker restart a completed test is required. Each subsequent action needs separate approval. Allow time for polling. See [owner workflow](ha-approved-actions.md#owner-workflow).

**Evidence.** The configuration, signed idle polls, owner page reachability and rejected agent access were verified. Both observed test requests expired. No successful owner approval or physical action was recorded at review. Never retry an uncertain outcome automatically.

**Undo.** Disable the poller or stop the broker to block new deliveries. An already claimed request may finish. Check actual state before reversing an action. Follow [broker cleanup](ha-approved-actions.md#stop-and-undo).

## Recording future changes

1. Before changing a rule, log its current state, affected devices, dependencies, possible conflicts and reversal in the private trial register. Record approval for live changes. Include UI edits, vendor schedules moved to Home Assistant and helper automations.
2. Allocate the next unused HA number for a new rule. Keep the number when editing. Add an index row and a section using the template below. Mark disabled or retired rules explicitly and preserve their history.
3. Compare Settings → Automations & scenes with the entity registry and this register. Check disabled entries separately. On the operator workstation, the ignored PowerShell 7 helper `.local/ha-automation-audit.ps1` compares current automation states and numeric UI configuration fingerprints with `.local/ha-automation-inventory.md`. Review differences before updating the baseline. It runs on demand and cannot see external schedules.
4. Record the actual test result, including a negative case, and what remains untested. Keep entity IDs, device names, credentials, addresses and raw exports private. Update the relevant runbook and shared context in the same PR.

### Entry template

- **Record, purpose and date** — stable HA number, owner request and current status.
- **Trigger and conditions** — event, schedule, time zone, delays, mode and expiry.
- **Actions and limits** — scope, dependencies, manual override and interactions with other systems.
- **Verification** — observed outcomes, date and outstanding checks.
- **Rollback** — stop procedure, prior state and how to verify independent operation.
