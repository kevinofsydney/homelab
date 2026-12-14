# Home Assistant trial diagnostics

VM 160 publishes selected values once per minute. VM 130 holds just the latest sample in RAM. The owner asks Hermes in a private Telegram chat for `/homeassistant`. The [skill](../config/hermes/skills/homeassistant/SKILL.md) reads a fixed URL as the Hermes user. No inbound connection to Home Assistant is needed by Hermes, and neither Hermes nor the collector holds a Home Assistant credential.

## What the sample means

Only the known state codes, lounge brightness, sample time and lighting automation trigger time pass validation. The camera values are switches. A disabled lighting automation or unavailable entity degrades the summary. After three minutes the service suppresses stale states. A missing sample cannot distinguish a Core outage from a broken publisher. The last trigger includes skipped runs. No execution traces, recordings, media titles, raw errors, resource metrics or event history are exported. Do not diagnose past failures from current state alone.

The LAN hop uses HTTP. The receiving interface and source address are restricted, but a hostile LAN could observe or falsify telemetry. Treat it as advisory. The read hop uses Tailscale. Hermes has sudo so the independent tailnet policy, receiver restrictions and absence of credentials matter. The owner and model provider may see the summary through normal Telegram and Hermes processing.

## Reproduce after approval

1. Record the current device addresses, assignments, expiry, affected configuration and undo steps in the private trial register. Check for existing units, includes, listeners and overlapping grants. Never reuse a reassigned address. Restrict the tailnet grant from `tag:hermes` to the single home-services tailnet IP and TCP 2285. Keep previous tests and grants.
2. On VM 130 install [ha_status.py](../scripts/ha_status.py) under `/opt/ha-trial-status/` and the [unit](../systemd/ha-trial-status.service) under `/etc/systemd/system/`. Supply root-owned mode 0600 `/opt/ha-trial-status/status.env` with LAN_IP, LAN_IF, TS_IP (home-services), HA_IP (trial LAN), HERMES_IP (tailnet) and EXPIRES (trial end in Unix seconds). Verify the unit, reload systemd and enable and start it. Only the HA guest may POST /sample on the LAN interface at TCP 2286.
3. Render the [publisher example](../config/ha-trial-status.yaml.example) with local entity IDs. Include it as `rest_command: !include ha_trial_status.yaml` when no such section exists. Otherwise merge only the new command. Preserve a copy before editing. Run `ha core check` before restarting Core. Create one automation with a time pattern of every minute, condition `{{ as_timestamp(now()) < REPLACE_EXPIRY }}` and action `rest_command.ha_trial_publish`. Verify after restart.
4. Set `hermes_ha_status_ip` in private inventory for future guard renders. Preserve other exceptions. Validate nft syntax before loading. Install the skill under the Hermes user's skills/devops directory and write `http://REPLACE_HOME_SERVICES_TS_IP:2285/status` to `/etc/homelab/ha-trial-status-url`. Reload the user gateway in a quiet window. A reload briefly disconnects Telegram and can issue a startup notice.
5. As Hermes, check two successive samples. Expect 404 for POST /status and GET /api/. From HA, expect 404 for LAN GET /status and 400 for malformed POST /sample. Confirm a response in the owner's private chat before considering any control actions.

## Rollback

Revoke only this grant first. Disable publishing, stop and disable the receiver, remove the isolated firewall exception and its inventory variable, and retire the skill and URL. Reload the gateway. Remove the publisher and its include after comparing current configuration with the saved original. Validate before restarting Core. Remove only approved trial files and verify other services. Publishing and serving expire automatically, but the configuration, grant and files require cleanup.

## Future assisted control

Keep the reader incapable of writes. A separate broker must check owner approval independently of VM 101, bind each approval to one target and action, expire and consume it once, reject arbitrary parameters and deny requests on error. Keep an audit trail and a kill switch. A Telegram message interpreted by a sudo-capable agent alone is insufficient. No control broker has been installed.
