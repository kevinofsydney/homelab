# Owner-approved Home Assistant actions

This trial keeps [diagnostics](ha-hermes-status.md) separate. Hermes can propose one fixed action. Each approval takes place on the owner's Tailscale device, outside the bot. A Telegram reply alone has no effect.

## Owner workflow

1. Connect to Tailscale and send `/homeassistant test` to Hermes privately. After every broker restart, an approved and acknowledged test is required before household proposals are accepted.
2. Check the link host against the saved home-services tailnet address and port 2288. Open it on your own untagged device, read the specific action and choose Approve once or Deny. Never enter credentials on this page. The browser must send the expected Host and Origin. A link preview cannot approve.
3. Ask Hermes for the result. A pending proposal expires in 120 seconds or at the trial deadline, whichever comes first. Claims happen every 15 seconds. A late approval may expire before the next poll. Only the latest result is retained. Requests cannot be replayed, automatically retried or bundled.
4. After the test, request one named action at a time. Five lights support on, off or reloading their own LIFX entry. Two fan sockets support power on or off. Apple TV supports integration reload only. A completed call records service return. Verify actual state separately. If a call went unconfirmed, check before making another request.

## Deployment and boundaries

Record addresses, expiry, existing files and undo steps privately. Require owner permission before deployment. Check the devices and IDs when restoring or replacing any device.

- VM 130 runs [the broker](../scripts/ha_approval.py) and [unit](../systemd/ha-trial-approve.service). Place the script in /opt/ha-trial-approve. Its root-only peer.env defines LAN_IP, LAN_IF, HA_IP, TS_IP, HERMES_IP, AGENT_NODE (stable ID), OWNER_ID (numeric Tailscale user ID) and EXPIRES (Unix seconds). Verify ownership and tagged identity with Tailscale whois. A distinct 32-byte random key is loaded by systemd from key in the same directory. Provision via a protected channel and never log the key.
- Bind both interactive ports to tailscale0. Grant tag:hermes only TCP 2287 on the broker in addition to existing grants. Set hermes_ha_proposal_ip in ignored inventory for future nft renders. Verify the agent address, stable node ID and tag on proposals. Only untagged nodes of the configured owner may confirm on TCP 2288. Any such device can approve, so revoke lost devices promptly. No public listener or port forwarding is needed. HTTP here relies on the Tailscale tunnel.
- VM 101 needs the [skill](../config/hermes/skills/homeassistant/SKILL.md) and /etc/homelab/ha-trial-proposal-url containing http://REPLACE_TS_IP:2287. Verify the guard, reload the user gateway and check its Telegram connection. Never give the bot a Home Assistant credential or the signing key.
- VM 160 runs [the pull client](../scripts/ha_claim.py) inside Core. Put it, the matching .ha_trial_key and ha_trial_peer.json with host (broker LAN IP) and expires (Unix seconds) under /config. Include the [two shell commands](../config/ha-trial-commands.yaml.example) under shell_command. Preserve existing YAML, check configuration and restart Core. The LAN endpoint on 2289 admits only the trial address. Messages are authenticated with HMAC-SHA256 and fresh nonces. LAN data is not encrypted, so an observer could see action codes and timing. No API token is transmitted. Keep both hosts and backups trusted.
- Render the [automation example](../config/ha-trial-actions.json.example) privately with verified entity IDs and matching expiry. Never template a target or service from bot input. Start with only the test condition in place of the choose block. Confirm identity enforcement, negative routes, one-use handoff, expiry and acknowledgment before relying on physical controls. The broker keeps pending state in memory and logs request ID, action, timestamp and transitions to journald. Restart discards pending proposals. The broker and HA deadline checks stop action delivery at expiry.

## Stop and undo

Disable the approved requests automation in Home Assistant or run `systemctl stop ha-trial-approve.service` on VM 130 to block new deliveries. An already claimed action may finish. Remove just the new Tailscale grant and guest egress exception. Restore the prior skill, retire the proposal URL and reload the gateway. Disable the unit, remove only the approved trial automation and command include after comparing with the saved configuration, then validate and restart Core. Retire the key on both ends and remove trial files with cleanup approval. Never restore an old key from a backup. Confirm diagnostics still work if Stage 1 remains active.
