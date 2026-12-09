#!/usr/bin/env bash
# External heartbeat for the homelab n8n, run every 5 minutes by n8n-heartbeat.timer.
# Pings healthchecks.io when n8n answers locally, and the check's /fail URL when it does not.
# If the VM, the Proxmox host, power or the internet link is down, the pings stop and
# healthchecks.io alerts the owner: the case Uptime Kuma on the same host cannot report.
# The ping URL is a systemd credential from /etc/homelab/n8n-heartbeat-url, never in the repo.
set -euo pipefail
url="$(< "${CREDENTIALS_DIRECTORY:?Run through n8n-heartbeat.service}/url")"
[[ "$url" == https://hc-ping.com/* ]] || { echo 'Unexpected heartbeat URL' >&2; exit 2; }
if curl -fsS -m 10 -o /dev/null http://127.0.0.1:5678/healthz; then
  curl -fsS -m 10 --retry 3 -o /dev/null "$url"
else
  curl -fsS -m 10 --retry 3 -o /dev/null "$url/fail"
  echo 'n8n /healthz failed; reported to the heartbeat' >&2
fi
