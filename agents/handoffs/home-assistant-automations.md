# Create or edit a Home Assistant automation

Use this guide for an owner request in plain language. No previous chat is needed. Start with [project rules](../../AGENTS.md), the [automation register](../../docs/home-assistant-automations.md) and the [live runbook](../../docs/home-assistant.md). The feasibility handoff predates deployment.

> Example request: “Change cinema mode so that pausing brings the lamp to 40%. Keep the existing schedule, stop behaviour and manual overrides.”

For this example, find HA-001 and edit it in place. Update both the pause action **and** the expected brightness used to detect manual changes. Otherwise the automation can mistake its own action for an override. Check the Hermes skill for assumptions about that level. This example does not authorize an edit.

## 1. Find the right rule

| Owner refers to | Start here | Preserve |
| --- | --- | --- |
| Cinema mode, playback or the lounge lamp | [HA-001](../../docs/home-assistant-automations.md#ha-001-cinema-mode) | Original brightness, manual overrides, session helper and diagnostics references |
| Status updates to Hermes | [HA-002](../../docs/home-assistant-automations.md#ha-002-hermes-diagnostics) | Read-only schema, privacy limits and expiry |
| Telegram action approvals | [HA-003](../../docs/home-assistant-automations.md#ha-003-approved-requests) | Independent owner approval, fixed targets, signed polling and expiry |
| Home Assistant down or recovered in Telegram | [Uptime Kuma](../../docs/home-assistant.md#uptime-kuma-monitor) | Existing external monitor and notification route. Avoid duplicating it inside HA. |
| A new routine | [Register template](../../docs/home-assistant-automations.md#entry-template) | Search for overlaps before assigning the next unused HA number. |

A register number, a Home Assistant configuration ID and an entity ID serve different purposes. The register number stays with the rule. Use the **configuration ID** to read and save the rule, and the **entity ID** for its enabled state, history and dependencies. Read the current configuration each time. A prior export or a repo example may be stale.

## 2. Check access and current state

- Check the branch, outstanding work and current main branch. Use an isolated worktree when needed. Respect [permissions](../permissions.md) and [security guidance](../../docs/security.md). Treat the trial deadline as real. If the VM has stopped, check the guard and owner decision before suggesting a restart.
- Repo access alone provides the design and change history. Live edits require an authorized operator session with network access and explicit approval for the requested effect. A direct instruction to apply a specified change can supply that approval. A request for advice or documentation does not. Neither a PR merge nor a Hermes chat grants general control.
- On the original operator workstation the private files live under the main checkout's ignored `.local/`, even from a linked worktree. Inspect helpers before running them. Use PowerShell 7 in the original Windows user session. The access file is encrypted for that user. Do not copy it into another checkout, send it to Hermes, ask for the token in chat or print authorization headers.

Run this read-only check from a normal or linked checkout on that workstation after confirming it is the intended repository:

```powershell
$root = Split-Path -Parent (git rev-parse --path-format=absolute --git-common-dir)
$private = Join-Path $root '.local'
$audit = Join-Path $private 'ha-automation-audit.ps1'
if (Test-Path -LiteralPath $audit) {
    & $audit
} else {
    Write-Output 'Private audit unavailable. Use an authorized Home Assistant session.'
}
```

If PowerShell 7 is bundled with an agent, use that runtime's `pwsh` executable. Do not relax execution policy. Check these private records locally:

| File under .local | Use |
| --- | --- |
| ha-automation-inventory.md | Map stable numbers to live IDs, expected states and configuration hashes. |
| ha-automation-audit.ps1 | Compare current state and saved UI configurations. Review every mismatch before overwriting anything. |
| ha-api-check.ps1 | Confirm the endpoint, Core version and integrations using the existing local credential. This is a read-only helper. |
| ha-trial-register.md | Record prior state, approval, rollback steps, verification and any external changes. |

For a fresh clone or another machine, use the owner's authorized Home Assistant UI under **Settings → Automations & scenes** if available. Inspect disabled rules and the entity registry too. Without access, prepare a sanitized design with unresolved targets clearly marked. Say which access is missing and leave the change marked proposed. Never guess device addresses, bypass the guard or treat the public examples as deployable inventory.

## 3. Prepare and apply one change

1. Translate the request into trigger, local time window, conditions, targets, action, manual override, end behaviour and failure handling. Resolve ordinary details from the current rule and the owner's preferences. Ask only about consequential ambiguity. Check LIFX groups, scenes, Alexa and Google Home routines for conflicts where visible. Keep external schedules intact unless specifically approved.
2. Verify actual entity capabilities and availability. Check any dependent helpers, scenes, scripts, dashboards, telemetry and approval mappings. If an automation is running, preserve the active session or wait for a safe point.
3. Before writing, save the original configuration, enabled state, relevant helper values and affected device states privately. Confirm ignored paths with `git check-ignore`. Record the proposed effect and undo steps in the private register. Re-read the target immediately before saving to catch concurrent edits.
4. **Edit:** open the existing rule, preserve its ID and unrelated settings, and save only the intended change. **Create:** use the UI to allocate a fresh ID, give the rule a descriptive name and record its mapping. Keep any action that could fire immediately guarded until live activation is authorized. Never clone an enabled rule onto the same trigger and targets.
5. For an authorized API workflow, use the existing workstation helper's endpoint checks and in-memory credential handling. The following paths were used on this installation. Verify compatibility after upgrades. Use the landing page for reachability. Authenticate all API calls and disable proxying and redirects. The local HTTP endpoint requires a trusted network.

| Operation | Method and path |
| --- | --- |
| Resolve state, entity and configuration IDs | `GET /api/states` and `GET /api/states/<automation_entity_id>` |
| Snapshot or verify a UI rule | `GET /api/config/automation/config/<config_id>` |
| Simulate decision templates without operating devices | `POST /api/template` with synthetic inputs |
| Save an approved edit | `POST /api/config/automation/config/<same_config_id>` with the complete edited rule body, omitting the top-level ID |
| Inspect execution | UI traces or authenticated WebSocket `trace/list` and `trace/get` |

Prefer the UI for a new rule when ID allocation or the API schema is uncertain. Do not edit live storage files. For YAML-managed rules, identify the actual source and follow its validation and reload procedure. Do not restart Core merely to edit a UI automation.

## 4. Verify, record and reverse

- Read back the saved rule and its enabled state. Compare targets, conditions, mode and timing with the request. Verify a matching case and a case that must do nothing. Include overnight boundaries, manual overrides, missing devices and restoration where relevant. A manual trigger can bypass normal conditions and operate real devices. Use it only when its effects are understood and authorized.
- Verify traces and actual state changes separately. A green Kuma monitor proves homepage availability. A fresh Hermes sample proves telemetry. Neither proves that a physical automation worked. If the real event must happen later, record the exact observation still needed.
- On failure, prevent further unwanted actions, reconcile device state with current manual choices and restore the previous rule and enabled state if safe. Disable a new failed rule. Preserve evidence and obtain approval before destructive cleanup.
- Update the [register](../../docs/home-assistant-automations.md#recording-future-changes), [shared context](../context.md) and affected runbooks in the same PR. Keep the original HA number for edits. Record disabled and retired rules. Keep live IDs, raw snapshots, site values and secrets private.
- Reconcile the private inventory after reviewing the diff. The local initial-hashes helper numbers rows by sorted ID, so use its hashes only after matching by configuration ID. Never replace the inventory wholesale. Rerun the audit and explain unrelated drift. Report what changed live, what was tested, what remains open and how to undo it.
